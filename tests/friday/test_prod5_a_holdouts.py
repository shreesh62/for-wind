"""prod5-a holdouts: production final-output audit lane A
(boot/state/recovery), base 5c946753.

Reproduced first on the base, final end states only:
(1) Control concurrency: control.json was a single slot.
    Concurrent CLI kill+pause both exited 0 ("requested"),
    but the second write overwrote the first before the 2s
    poll, so one command silently never ran (pause lost;
    reversed order loses the kill). Commands now queue as
    unique files and apply in timestamp order; the legacy
    slot is still honoured.
(2) Second-instance recovery: a degraded second instance
    never promoted when the owner died (kill -9). Panel
    kept serving, health degraded, but scheduler/watchers/
    control/heartbeat stayed dead forever and heartbeat.json
    kept claiming the dead pid was running. It now retries
    ownership (flock still arbitrates; a live owner is never
    stolen from, two waiters promote exactly one) and stays
    honestly degraded about surface/kernel/voice.
(3) Corrupt storage boot: profiles root as a file (or other
    unwritable state) bricked the launcher with a raw
    traceback. Then the standard boot refusal (named cause,
    next step, exit 2); prod19-a superseded it with
    quarantine-preserved degraded boot, and the boot test
    below asserts that end state (suite56-a).

Plus neighbours: corrupt queued record does not block later
commands, pre-start/old queued commands never replay (an old
reset_kill must not undo a later kill), duplicate ids apply
once, symlinked queue paths are refused, many concurrent
writers all land exactly once.

Synthetic tmp data only; voice off, no surface, no PC, no
sends, no real secrets, free only.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def _daemon(tmp_path):
    from friday.daemon.core import JarvisDaemon
    panel = SimpleNamespace(profile_dir=tmp_path, paused=False)
    daemon = JarvisDaemon(panel, state_dir=tmp_path / "daemon")
    calls = []
    for name in ("pause", "resume", "kill", "reset_kill"):
        setattr(daemon, name,
                (lambda n: lambda source="cli":
                 calls.append(n))(name))
    return daemon, calls


# ---------------------------------------------------------- control queue
def test_concurrent_control_writers_all_apply_in_order(tmp_path):
    from friday.daemon.core import write_control_request
    daemon, calls = _daemon(tmp_path)
    now = time.time()
    # Same poll window, explicit order: kill then pause then
    # reset_kill. Single-slot control.json kept only the last.
    write_control_request(tmp_path / "daemon", "kill", ts=now)
    write_control_request(tmp_path / "daemon", "pause",
                          ts=now + 0.01)
    write_control_request(tmp_path / "daemon", "reset_kill",
                          ts=now + 0.02)
    daemon._control_tick()
    assert calls == ["kill", "pause", "reset_kill"]
    assert list((tmp_path / "daemon" / "control.d").iterdir()) == []


def test_many_concurrent_writers_exactly_once(tmp_path):
    from friday.daemon.core import write_control_request
    daemon, calls = _daemon(tmp_path)
    actions = ["pause", "resume"] * 20
    threads = [threading.Thread(
        target=write_control_request,
        args=(tmp_path / "daemon", action)) for action in actions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    daemon._control_tick()
    assert sorted(calls) == sorted(actions)
    assert len(calls) == 40


def test_corrupt_queued_record_does_not_block_later(tmp_path):
    from friday.daemon.core import write_control_request
    daemon, calls = _daemon(tmp_path)
    now = time.time()
    write_control_request(tmp_path / "daemon", "pause", ts=now)
    queue = tmp_path / "daemon" / "control.d"
    (queue / f"{int((now + 0.01) * 1000):013d}-corrupt.json"
     ).write_text("{not json", encoding="utf-8")
    write_control_request(tmp_path / "daemon", "kill",
                          ts=now + 0.02)
    daemon._control_tick()
    assert calls == ["pause", "kill"]
    assert any("control read" in e["error"]
               for e in daemon.errors)


def test_legacy_slot_and_queue_order_by_timestamp(tmp_path):
    from friday.daemon.core import write_control_request
    daemon, calls = _daemon(tmp_path)
    now = time.time()
    # Legacy writer (older CLI) lands between two queued ones.
    (tmp_path / "daemon" / "control.json").write_text(json.dumps(
        {"action": "pause", "source": "cli",
         "ts": now + 0.01, "id": "legacy1"}), encoding="utf-8")
    write_control_request(tmp_path / "daemon", "kill", ts=now)
    write_control_request(tmp_path / "daemon", "reset_kill",
                          ts=now + 0.02)
    daemon._control_tick()
    assert calls == ["kill", "pause", "reset_kill"]


def test_duplicate_id_applies_once(tmp_path):
    daemon, calls = _daemon(tmp_path)
    now = time.time()
    queue = tmp_path / "daemon" / "control.d"
    queue.mkdir(parents=True, exist_ok=True)
    for offset in (0, 0.01):
        (queue / f"{int((now + offset) * 1000):013d}-dup.json"
         ).write_text(json.dumps(
             {"action": "kill", "source": "cli",
              "ts": now + offset, "id": "same-id"}),
             encoding="utf-8")
    daemon._control_tick()
    assert calls == ["kill"]


def test_pre_start_and_old_commands_never_replay(tmp_path):
    from friday.daemon.core import write_control_request
    daemon, calls = _daemon(tmp_path)
    # Queued before this daemon owned the loops: discarded at
    # start, not replayed.
    write_control_request(tmp_path / "daemon", "reset_kill")
    daemon.start(acquire_lock=True, first_tick_delay=False)
    try:
        daemon._control_tick()
        assert calls == []
        # A restored old queue record arriving after start is
        # likewise ignored, however fresh its file is.
        write_control_request(
            tmp_path / "daemon", "reset_kill",
            ts=time.time() - 3600)
        daemon._control_tick()
        assert calls == []
        # A genuinely new command still applies.
        write_control_request(tmp_path / "daemon", "pause")
        daemon._control_tick()
        assert calls == ["pause"]
    finally:
        daemon.stop()


def test_symlinked_queue_refused(tmp_path):
    import pytest
    from friday.daemon.core import write_control_request
    daemon, calls = _daemon(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    queue = tmp_path / "daemon" / "control.d"
    try:
        queue.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(OSError):
        write_control_request(tmp_path / "daemon", "kill")
    assert list(outside.iterdir()) == []
    daemon._control_tick()
    assert calls == []


def test_cli_concurrent_invocations_queue_both(tmp_path,
                                                monkeypatch):
    # Two CLI mains racing in-process (the subprocess form is
    # covered end-to-end below): both must queue, neither may
    # overwrite the other.
    from friday.daemon.__main__ import main
    daemon_dir = tmp_path / "profiles" / "default" / "daemon"
    daemon_dir.mkdir(parents=True)
    (daemon_dir / "heartbeat.json").write_text(json.dumps(
        {"state": "running", "heartbeat_at": time.time()}),
        encoding="utf-8")
    monkeypatch.setenv("JARVIS_PROFILES_ROOT",
                       str(tmp_path / "profiles"))
    results = {}
    threads = [threading.Thread(
        target=lambda a=action: results.__setitem__(
            a, main([a]))) for action in ("kill", "pause")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert results == {"kill": 0, "pause": 0}
    queued = list((daemon_dir / "control.d").glob("*.json"))
    assert len(queued) == 2
    assert sorted(json.loads(p.read_text(encoding="utf-8"))["action"]
                  for p in queued) == ["kill", "pause"]


# ---------------------------------------------------------- real boot e2e
def _child_env(tmp_path, port, **overrides):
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
        JARVIS_HOST="127.0.0.1", JARVIS_PORT=str(port),
        JARVIS_ALLOW_UNAUTHENTICATED_LOCAL="1")
    env.update(overrides)
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    return env


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _boot(tmp_path):
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "friday.api.server"],
        cwd=str(ROOT), env=_child_env(tmp_path, port),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    return proc, port


def _wait_health(proc, port, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AssertionError(
                "boot exited early:\n" + proc.stdout.read()[-3000:])
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/health",
                    timeout=2) as resp:
                return json.loads(resp.read())
        except Exception:
            time.sleep(0.5)
    raise AssertionError("health never came up")


def test_second_instance_promotes_and_concurrent_cli(tmp_path):
    owner, owner_port = _boot(tmp_path)
    waiters = []
    try:
        assert _wait_health(owner, owner_port)["degraded"] is False
        # Two degraded waiters on the same profile.
        for _ in range(2):
            proc, port = _boot(tmp_path)
            waiters.append((proc, port))
            assert _wait_health(proc, port)["degraded"] is True
        daemon_dir = (tmp_path / "profiles" / "default"
                      / "daemon")
        heartbeat = json.loads(
            (daemon_dir / "heartbeat.json").read_text(encoding="utf-8"))
        # Live owner is never stolen from.
        assert heartbeat["pid"] == owner.pid

        owner.kill()  # kill -9: no cleanup, stale lock/heartbeat
        owner.wait(timeout=30)

        # Exactly one waiter promotes: heartbeat + lock become
        # that waiter's, within a bounded window.
        promoted = None
        deadline = time.time() + 60
        while time.time() < deadline:
            heartbeat = json.loads(
                (daemon_dir / "heartbeat.json").read_text(encoding="utf-8"))
            if heartbeat["pid"] in [p.pid for p, _ in waiters] \
                    and time.time() - heartbeat["heartbeat_at"] < 20:
                promoted = heartbeat["pid"]
                break
            time.sleep(1)
        assert promoted is not None, heartbeat
        lock_record = json.loads(
            (daemon_dir / "daemon.lock").read_text(encoding="utf-8").strip())
        assert lock_record["pid"] == promoted

        # Concurrent CLI kill+pause against the promoted
        # daemon: both apply (base lost one, both exited 0).
        env = _child_env(tmp_path, _free_port())
        procs = [subprocess.Popen(
            [sys.executable, "-m", "friday.daemon", action],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            for action in ("kill", "pause")]
        for proc in procs:
            _out, _err = proc.communicate(timeout=60)
            assert proc.returncode == 0, _out + _err
        profile_dir = tmp_path / "profiles" / "default"
        deadline = time.time() + 30
        while time.time() < deadline:
            if (profile_dir / "kill-switch.state").exists() \
                    and (profile_dir / "pause.state").exists():
                break
            time.sleep(0.5)
        assert (profile_dir / "kill-switch.state").exists()
        assert (profile_dir / "pause.state").exists()
        # Heartbeat is written on the daemon tick and can lag
        # the state files by one tick; poll for both flags.
        deadline = time.time() + 30
        heartbeat = {}
        while time.time() < deadline:
            heartbeat = json.loads(
                (daemon_dir / "heartbeat.json").read_text(
                    encoding="utf-8"))
            if heartbeat.get("killed") is True \
                    and heartbeat.get("paused") is True:
                break
            time.sleep(0.5)
        assert heartbeat["pid"] == promoted
        assert heartbeat["killed"] is True
        assert heartbeat["paused"] is True
    finally:
        for proc, _port in [(owner, owner_port)] + waiters:
            if proc.poll() is None:
                if os.name == "nt":
                    # TerminateProcess kills only the leader;
                    # children it spawned survive holding
                    # profile DBs (router.db WinError 32 at
                    # tmp teardown, run49).  Kill the tree
                    # while the leader is still alive to be
                    # identified by taskkill /T.
                    from friday.process_kill import (
                        hard_kill_tree)
                    hard_kill_tree(proc, timeout=30)
                else:
                    proc.terminate()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=30)


def test_boot_profiles_root_is_file_friendly_refusal(tmp_path):
    # prod19-a supersedes the prod5 rc2 refusal: a
    # profiles root standing as a file is quarantined
    # with its bytes preserved and the panel boots
    # degraded with the notice visible, instead of
    # refusing (or hanging a boot that now succeeds).
    # Bounded health wait, process always cleaned up.
    (tmp_path / "profiles").write_text("not a folder",
                                       encoding="utf-8")
    proc, port = _boot(tmp_path)
    output = ""
    try:
        health = _wait_health(proc, port, timeout=60)
        assert health["status"] in ("ok", "degraded")
        assert proc.poll() is None
        assert (tmp_path / "profiles").is_dir()
        kept = sorted(tmp_path.glob("profiles.corrupt-*"))
        assert len(kept) == 1
        assert kept[0].read_text(
            encoding="utf-8") == "not a folder"
        # Degraded notice visible on the live panel, not
        # a silent quarantine.
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/panel/profile",
                timeout=10) as resp:
            profile = json.loads(resp.read())
        notices = " ".join(profile["degraded_notices"])
        assert "profiles was not a folder" in notices
        assert kept[0].name in notices
        assert "bytes preserved" in notices
    finally:
        if proc.poll() is None:
            if os.name == "nt":
                from friday.process_kill import (
                    hard_kill_tree)
                hard_kill_tree(proc, timeout=30)
            else:
                proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=30)
        if proc.stdout is not None:
            output = proc.stdout.read()
    assert proc.poll() is not None
    assert "Traceback" not in output

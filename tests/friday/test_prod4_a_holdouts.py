"""prod4-a holdouts: production final-output audit lane A
(boot/state), base 7ffbf443.

Reproduced first on the base, final end states only:
(1) Boot env: a binary/corrupt .env crashed load_env with a
    raw UnicodeDecodeError traceback (dotenv_values was
    guarded, load_dotenv was not), bricking every launcher;
    a UTF-8 BOM (Windows editor) silently dropped the first
    variable in the file, which is exactly where first-run
    puts REMOTE_API_KEY/JARVIS_PORT.
(2) Profile create: validation ran inside save(), after
    create() had already mkdir'd the profile + memory
    folders, so every refused create (traversal name,
    overlong name, invalid fields) left orphan folders in
    the profiles root; a non-Profile argument raised an
    untyped AttributeError.
(3) CLI argv echo: the daemon CLI (argparse) and the
    installer first_run echoed unknown argument values
    verbatim, so a secret pasted on the command line landed
    in terminal/service logs -- the class prod3-a closed
    for the server launcher, still open on its siblings.

Plus verified end states: real subprocess boot -> job +
memory over HTTP -> kill -9 -> restart reads them back;
scheduler exactly-once across two instances and after a
kill-mid-run lease expires; cloud queue offline sync keeps
the task local and claims exactly once; corrupt brain.db
boots degraded with the corrupt copy quarantined.

Synthetic tmp data only; voice off, dry-run, no PC, no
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

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKE_SECRET = "prod4-fake-secret-value-9f8e7d6c"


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
        FRIDAY_REQUIRE_REAL_CHROME="0")
    env.update(overrides)
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    return env


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# ---------------------------------------------------------- boot env
def test_load_env_binary_and_bom(tmp_path, monkeypatch):
    from friday.api import server
    # Binary garbage before real lines: no traceback, the
    # readable lines still load (fallback parser semantics).
    binary = tmp_path / "binary.env"
    binary.write_bytes(
        b"\xff\xfe\x00garbage\nJARVIS_PORT=18931\n")
    monkeypatch.setenv("JARVIS_ENV_FILE", str(binary))
    monkeypatch.delenv("JARVIS_PORT", raising=False)
    server.load_env()
    assert os.environ.get("JARVIS_PORT") == "18931"

    # BOM: the first variable must not silently vanish.
    bom = tmp_path / "bom.env"
    bom.write_bytes(
        b"\xef\xbb\xbfJARVIS_PORT=18932\n"
        b"REMOTE_API_KEY=prod4-test-key\n")
    monkeypatch.setenv("JARVIS_ENV_FILE", str(bom))
    monkeypatch.delenv("JARVIS_PORT", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    server.load_env()
    assert os.environ.get("JARVIS_PORT") == "18932"
    assert os.environ.get("REMOTE_API_KEY") == "prod4-test-key"

    # Oversized env file is corrupt config: ignored whole,
    # bounded, never a stall or a partial load.
    huge = tmp_path / "huge.env"
    huge.write_bytes(b"JARVIS_PORT=18933\nPAD=" + b"x" * 2_000_000)
    monkeypatch.setenv("JARVIS_ENV_FILE", str(huge))
    monkeypatch.delenv("JARVIS_PORT", raising=False)
    server.load_env()
    assert "JARVIS_PORT" not in os.environ


def test_boot_binary_env_reaches_friendly_refusal(tmp_path):
    binary = tmp_path / "binary.env"
    binary.write_bytes(b"\xff\xfe\x00garbage\nJARVIS_PORT=1\n")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        result = subprocess.run(
            [sys.executable, "-m", "friday.api.server"],
            cwd=str(ROOT),
            env=_child_env(
                tmp_path, JARVIS_HOST="127.0.0.1",
                JARVIS_PORT=str(port),
                JARVIS_ENV_FILE=str(binary)),
            capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace")
    finally:
        sock.close()
    assert result.returncode == 2, result.stdout + result.stderr
    assert "already in use" in result.stdout
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "profiles").exists()


# ------------------------------------------------------ profile create
def test_invalid_profile_create_leaves_no_orphans(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    for bad in ("../evil", "/abs", "a/b", "", "x" * 300):
        with pytest.raises(ValueError):
            store.create(Profile(user_name=bad))
    with pytest.raises((TypeError, ValueError)):
        store.create("Alice Example")  # not a Profile
    with pytest.raises((TypeError, ValueError)):
        store.save("Alice Example")
    # No orphan folders, no active pointer, nothing listed.
    assert list(tmp_path.iterdir()) == []
    assert store.list_profiles() == []
    assert store.active_profile() is None
    # A valid create still lands exactly one profile.
    store.create(Profile(user_name="Alice Example"))
    assert store.list_profiles() == ["alice-example"]
    assert store.active_profile() == "alice-example"


# ---------------------------------------------------------- argv echo
@pytest.mark.parametrize("argv", [
    ["-m", "friday.daemon", "status", "--bogus", FAKE_SECRET],
    ["-m", "friday.daemon", FAKE_SECRET],
    ["packaging/first_run.py", FAKE_SECRET],
    ["packaging/first_run.py", "--no-input", FAKE_SECRET],
])
def test_cli_unknown_args_never_echo_values(tmp_path, argv):
    result = subprocess.run(
        [sys.executable, *argv], cwd=str(ROOT),
        env=_child_env(tmp_path),
        capture_output=True, text=True, timeout=120,
        encoding="utf-8", errors="replace")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "usage:" in (result.stdout + result.stderr).lower()
    assert FAKE_SECRET not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


# ------------------------------------------- real boot/kill/restart
def _boot(tmp_path, port):
    proc = subprocess.Popen(
        [sys.executable, "-m", "friday.api.server"],
        cwd=str(ROOT),
        env=_child_env(
            tmp_path, JARVIS_HOST="127.0.0.1",
            JARVIS_PORT=str(port),
            JARVIS_ALLOW_UNAUTHENTICATED_LOCAL="1"),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/health",
                    timeout=2) as resp:
                if resp.status == 200:
                    return proc
        except Exception:
            time.sleep(0.5)
    out = ""
    if proc.poll() is not None and proc.stdout:
        out = proc.stdout.read()
    raise AssertionError(f"server did not boot: {out[-2000:]}")


def _http(port, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read())


def test_real_boot_kill9_restart_final_state(tmp_path):
    port = _free_port()
    proc = _boot(tmp_path, port)
    try:
        status, job = _http(port, "/api/panel/jobs", {
            "goal": "prod4 survive kill", "toggle": "files",
            "kind": "once", "run_at": time.time() + 86400})
        assert status == 200, job
        job_id = job["job"]["id"]
        status, _mem = _http(port, "/api/panel/memory", {
            "kind": "fact", "text": "prod4 fact survive kill"})
        assert status == 200
        status, queued = _http(port, "/api/panel/queue", {
            "goal": "prod4 offline queued",
            "idempotency_key": "prod4-queue-1"})
        assert status == 200, queued
    finally:
        proc.kill()  # kill -9: no shutdown hooks run
        proc.wait(timeout=30)
    assert proc.returncode != 0

    port2 = _free_port()
    proc2 = _boot(tmp_path, port2)
    try:
        status, jobs = _http(port2, "/api/panel/jobs")
        assert status == 200
        goals = {j["id"]: j["goal"] for j in jobs["jobs"]}
        assert goals.get(job_id) == "prod4 survive kill"
        status, mem = _http(
            port2, "/api/panel/memory?query=prod4")
        assert status == 200
        assert any("prod4 fact survive" in item["text"]
                   for item in mem["items"])
        status, queue = _http(port2, "/api/panel/queue")
        assert status == 200
        keys = [t["idempotency_key"]
                for t in queue["queue"]["tasks"]]
        assert keys.count("prod4-queue-1") == 1
    finally:
        proc2.terminate()
        try:
            proc2.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc2.kill()
            proc2.wait(timeout=30)


# ------------------------------------- scheduler / cloud / corrupt
def _scheduler(path, runner):
    from friday.brain.scheduler import Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    return Scheduler(
        Path(path), ProfileGate(Profile(user_name="t")),
        runner=runner)


def test_scheduler_exactly_once_and_lease_recovery(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    lock = threading.Lock()

    def runner(job):
        with lock:
            runs.append(job.id)
        time.sleep(0.2)
        return {"status": "done"}

    first = _scheduler(tmp_path, runner)
    second = _scheduler(tmp_path, runner)
    try:
        job = first.create(Job(
            goal="exactly once", toggle="files", kind="once",
            run_at=time.time() - 5))
        threads = [threading.Thread(target=s.run_due)
                   for s in (first, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert runs == [job.id]
        assert first.get(job.id).runs_done == 1

        # Kill-mid-run shape: a live claim lease blocks a
        # duplicate; once the lease is in the past (the
        # owner died), the job fires exactly once more.
        stuck = first.create(Job(
            goal="lease recovery", toggle="files",
            kind="once", run_at=time.time() - 5))
        first._conn.execute(
            "UPDATE jobs SET claim_until=? WHERE id=?",
            (time.time() + 3600, stuck.id))
        first._conn.commit()
        assert second.run_due()[0]["status"] == \
            "claimed_elsewhere"
        assert stuck.id not in runs
        first._conn.execute(
            "UPDATE jobs SET claim_until=? WHERE id=?",
            (time.time() - 5, stuck.id))
        first._conn.commit()
        assert second.run_due()[0]["status"] == "done"
        assert runs.count(stuck.id) == 1
        assert second.run_due() == []
    finally:
        first.close()
        second.close()


def test_cloud_offline_keeps_local_and_claims_once(tmp_path):
    from friday.cloudqueue.core import (
        CloudQueueClient, LocalQueue, RequestSigner)
    queue = LocalQueue(tmp_path)
    other = LocalQueue(tmp_path)
    try:
        queue.enqueue("offline task", idempotency_key="off-1")
        signer = RequestSigner("dev1", lambda: "test-secret")

        def offline(method, path, body, headers):
            raise ConnectionError("offline")

        client = CloudQueueClient(queue, signer, offline)
        result = client.sync()
        assert result["status"] == "offline"
        assert result["pushed"] == 0
        # Still local, exactly one copy, claimable once.
        assert queue.status_view()["counts"] == {
            "queued_local": 1}
        claims = []
        threads = [
            threading.Thread(
                target=lambda q=q: claims.extend(
                    t.idempotency_key
                    for t in q.claim_ready_gui()))
            for q in (queue, other)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert claims == ["off-1"]
    finally:
        queue.close()
        other.close()


@pytest.fixture(autouse=True)
def _panel_env(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")


def test_corrupt_brain_db_boots_degraded_quarantined(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Test User")
    profile.settings = {"onboarded": True}
    store.create(profile)

    def make():
        prof = store.load("Test User")
        return PanelState(
            profile=prof, store=ProfileStore(tmp_path),
            production=False,
            broker=CredentialBroker(prof, InMemoryBackend()))

    panel = make()
    panel.close()
    brain = tmp_path / "test-user" / "brain.db"
    brain.write_bytes(b"\x00\xffgarbage" * 500)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(brain) + suffix)
        if sidecar.exists():
            sidecar.unlink()
    panel = make()
    try:
        assert any("brain.db was corrupt" in notice
                   for notice in panel.degraded_notices), \
            panel.degraded_notices
        quarantined = list(
            (tmp_path / "test-user").glob("brain.corrupt-*.db"))
        assert len(quarantined) == 1
        assert panel.scheduler.list() == []
    finally:
        panel.close()
    assert panel.close_errors == []

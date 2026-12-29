"""prod3-a holdouts: production final-output audit lane A
(boot/state), base 02cd665d.

Reproduced first on the base, final end states only:
(1) Boot: server main(argv) ignored argv entirely, so
    --help / a typo'd flag silently booted the full server
    (profile/daemon/surface side effects); and load_env
    imported python-dotenv before main()'s friendly
    dependency guidance, so a missing dotenv was a raw
    ModuleNotFoundError traceback bricking every launcher.
(2) Scheduler: a job cancelled/paused/edited while its
    runner was executing completed for real, but the final
    state showed cancelled with no last_run/last_status and
    no notification: executed work was invisible.
(3) Closed stores: panel close (restart/shutdown) left
    memory/scheduler/cloud raising AttributeError
    ('NoneType' has no attribute 'execute') or
    ProgrammingError on a dead connection, i.e. untyped
    500s for requests/ticks racing shutdown.
(4) Profile merge: standing rules (always-allow approvals),
    autonomy preset and onboarded were outside the
    cross-instance merge-on-save, so a stale second
    instance's unrelated settings save resurrected a deleted
    rule and reverted the preset.

Synthetic tmp data only; voice off, dry-run, no PC, no
sends, no real secrets, free only.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKE_SECRET = "prod3a-fake-secret-value-0123456789"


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


def _run_child(tmp_path, argv, **env_overrides):
    return subprocess.run(
        [sys.executable, *argv], cwd=str(ROOT),
        env=_child_env(tmp_path, **env_overrides),
        capture_output=True, text=True, timeout=120,
        encoding="utf-8", errors="replace")


# ---------------------------------------------------------- boot argv
@pytest.mark.parametrize("argv", [
    ["-m", "friday.api.server", "--help"],
    ["-m", "jarvis.api.server", "-h"],
    ["start_jarvis.py", "--help"],
    ["main.py", "--help"],
])
def test_help_answers_without_booting(tmp_path, argv):
    result = _run_child(tmp_path, argv)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "usage:" in result.stdout
    assert "JARVIS_HOST" in result.stdout
    # No boot side effects: no profile tree was created.
    assert not (tmp_path / "profiles").exists()


@pytest.mark.parametrize("bad", [
    ["--prot", "8802"], ["--port=8802"], ["serve"],
    ["--help", "extra"], [FAKE_SECRET],
])
def test_unknown_args_refuse_without_booting_or_echoing(
        tmp_path, bad):
    result = _run_child(
        tmp_path, ["-m", "friday.api.server", *bad])
    assert result.returncode == 2, result.stdout + result.stderr
    assert "unknown argument" in result.stdout
    assert "usage:" in result.stdout
    assert FAKE_SECRET not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "profiles").exists()


def test_main_rejects_non_string_argv_without_side_effects(
        tmp_path, monkeypatch, capsys):
    from friday.api import server
    monkeypatch.setenv(
        "JARVIS_PROFILES_ROOT", str(tmp_path / "profiles"))
    assert server.main([123]) == 2
    assert server.main("serve") == 2
    assert "usage:" in capsys.readouterr().out
    assert not (tmp_path / "profiles").exists()


# ------------------------------------------------- dotenv-missing boot
def _dotenv_stub(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "dotenv.py").write_text(
        "raise ImportError('dotenv blocked by prod3-a test')\n",
        encoding="utf-8")
    return stub


def test_load_env_fallback_parses_and_unmasks_placeholder(
        tmp_path):
    stub = _dotenv_stub(tmp_path)
    env_file = tmp_path / "jarvis.env"
    env_file.write_text(
        "# comment\n"
        "export JARVIS_PORT=8899\n"
        'REMOTE_API_KEY="real-generated-key-123"\n'
        "JARVIS_HOST='127.0.0.1' # loopback\n"
        "PLAIN=value # trailing comment\n"
        "QUOTED_HASH=\"a#b\"\n",
        encoding="utf-8")
    code = (
        "import os, json\n"
        "os.environ['REMOTE_API_KEY'] = 'change-me'\n"
        "from friday.api.server import load_env\n"
        "load_env(); load_env()\n"
        "print(json.dumps({k: os.environ.get(k) for k in "
        "('JARVIS_PORT','REMOTE_API_KEY','JARVIS_HOST',"
        "'PLAIN','QUOTED_HASH')}))\n")
    result = _run_child(
        tmp_path, ["-c", code],
        JARVIS_ENV_FILE=str(env_file),
        PYTHONPATH=str(stub) + os.pathsep + str(ROOT))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    # Warned exactly once across two load_env calls.
    assert result.stdout.count("built-in .env parser") == 1
    values = json.loads(result.stdout.strip().splitlines()[-1])
    assert values == {
        "JARVIS_PORT": "8899",
        # Placeholder export does not mask the file's real key.
        "REMOTE_API_KEY": "real-generated-key-123",
        "JARVIS_HOST": "127.0.0.1",
        "PLAIN": "value",
        "QUOTED_HASH": "a#b",
    }


def test_boot_without_dotenv_reaches_friendly_refusal(tmp_path):
    stub = _dotenv_stub(tmp_path)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        result = _run_child(
            tmp_path, ["-m", "friday.api.server"],
            JARVIS_HOST="127.0.0.1", JARVIS_PORT=str(port),
            PYTHONPATH=str(stub) + os.pathsep + str(ROOT))
    finally:
        sock.close()
    # Occupied-port guidance, not a dotenv traceback, and the
    # refusal happens before any profile side effects.
    assert result.returncode == 2, result.stdout + result.stderr
    assert "already in use" in result.stdout
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "profiles").exists()


# ------------------------------------------------ scheduler superseded
def _scheduler(tmp_path, runner, gate=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    return Scheduler(
        tmp_path, gate or ProfileGate(Profile(user_name="t")),
        runner=runner)


def test_cancel_during_run_records_and_notifies_outcome(tmp_path):
    from friday.brain.scheduler import Job
    holder = {}

    def runner(job):
        holder["s"].cancel(job.id)
        return {"status": "done", "detail": "sent the summary"}

    s = _scheduler(tmp_path, runner)
    holder["s"] = s
    job = s.create(Job(goal="daily summary", toggle="files",
                       kind="once", run_at=time.time() - 5))
    result = s.run_due()[0]
    assert result["status"] == "superseded"
    stored = s.get(job.id)
    # Not resurrected, but the executed run is on the record.
    assert stored.status == "cancelled"
    assert stored.last_status == "done"
    assert stored.last_run is not None
    assert stored.runs_done == 1
    notes = s.notifications()
    assert len(notes) == 1
    assert "daily summary" in notes[0]["title"]
    assert "cancelled while it ran" in notes[0]["body"]
    assert "sent the summary" in notes[0]["body"]
    # And it never refires.
    assert s.run_due() == []


def test_pause_and_edit_during_run_keep_outcome_visible(tmp_path):
    from friday.brain.scheduler import Job
    holder = {}
    mode = {"action": "pause"}

    def runner(job):
        if mode["action"] == "pause":
            holder["s"].pause(job.id)
        else:
            holder["s"].update(
                job.id, goal="renamed mid-run", kind="once",
                run_at=time.time() + 86400)
        return {"status": "done", "detail": "did the work"}

    s = _scheduler(tmp_path, runner)
    holder["s"] = s
    job = s.create(Job(goal="pause me", toggle="files",
                       kind="daily", daily_time="09:00"))
    s._conn.execute(
        "UPDATE jobs SET next_run=? WHERE id=?",
        (time.time() - 5, job.id))
    s._conn.commit()
    assert s.run_due()[0]["status"] == "superseded"
    stored = s.get(job.id)
    assert stored.status == "paused"
    assert stored.last_status == "done"
    assert any("paused while it ran" in n["body"]
               for n in s.notifications())

    mode["action"] = "edit"
    job2 = s.create(Job(goal="edit me", toggle="files",
                        kind="once", run_at=time.time() - 5))
    assert s.run_due()[0]["status"] == "superseded"
    stored2 = s.get(job2.id)
    # The edit stands; the executed outcome is still recorded.
    assert stored2.goal == "renamed mid-run"
    assert stored2.status == "active"
    assert stored2.last_status == "done"
    assert any("changed while it ran" in n["body"]
               for n in s.notifications())


def test_error_during_cancel_notifies_failure(tmp_path):
    from friday.brain.scheduler import Job
    holder = {}

    def runner(job):
        holder["s"].cancel(job.id)
        return {"status": "error", "detail": "disk full"}

    s = _scheduler(tmp_path, runner)
    holder["s"] = s
    job = s.create(Job(goal="failing job", toggle="files",
                       kind="once", run_at=time.time() - 5))
    assert s.run_due()[0]["status"] == "superseded"
    stored = s.get(job.id)
    assert stored.status == "cancelled"
    assert stored.last_status == "error"
    assert any("disk full" in n["body"]
               for n in s.notifications())


def test_gate_denied_superseded_stays_silent(tmp_path):
    """Runner never ran: no executed-outcome notification."""
    from types import SimpleNamespace
    from friday.brain.scheduler import Job
    holder = {}

    class DenyGate:
        def check(self, toggle, action):
            holder["s"].cancel(holder["job_id"])
            return SimpleNamespace(
                allowed=False, needs_approval=False,
                reason="proactive off")

    s = _scheduler(
        tmp_path, lambda j: {"status": "done"}, gate=DenyGate())
    holder["s"] = s
    job = s.create(Job(goal="denied job", toggle="files",
                       kind="once", run_at=time.time() - 5))
    holder["job_id"] = job.id
    assert s.run_due()[0]["status"] == "superseded"
    assert s.get(job.id).status == "cancelled"
    assert s.notifications() == []


# ------------------------------------------------------- closed stores
def test_closed_stores_raise_typed_error(tmp_path):
    from friday.brain.memory import ProfileMemory
    from friday.brain.scheduler import Job
    from friday.cloudqueue.core import LocalQueue
    from friday.sqlite_guard import StoreClosedError

    assert issubclass(StoreClosedError, (OSError, ValueError))

    s = _scheduler(tmp_path / "sched",
                   lambda j: {"status": "done"})
    s.create(Job(goal="x job", toggle="files", kind="once",
                 run_at=time.time() + 3600))
    s.close()
    s.close()  # idempotent
    with pytest.raises(StoreClosedError):
        s.list()
    with pytest.raises(StoreClosedError):
        s.run_due()

    q = LocalQueue(tmp_path / "cloud")
    q.enqueue("queued thing", idempotency_key="k-closed-1")
    q.close()
    q.close()
    with pytest.raises(StoreClosedError):
        q.status_view()
    with pytest.raises(StoreClosedError):
        q.enqueue("after close", idempotency_key="k-closed-2")

    m = ProfileMemory(tmp_path / "mem")
    m.add_fact("the probe fact is stored")
    assert m.counts()["fact"] == 1
    m.close()
    m.close()
    with pytest.raises(StoreClosedError):
        m.counts()
    with pytest.raises(StoreClosedError):
        m.add_fact("after close fact")


# ------------------------------------------------------ profile merge
@pytest.fixture(autouse=True)
def _panel_env(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _two_panels(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    from friday.profile.model import StandingRule
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Test User")
    profile.standing_rules = [StandingRule(
        id="rule-alpha", toggle="messaging",
        action_pattern="send:*", note="probe")]
    profile.settings = {"onboarded": True}
    store.create(profile)

    def make():
        prof = store.load("Test User")
        return PanelState(
            profile=prof, store=ProfileStore(tmp_path),
            production=False,
            broker=CredentialBroker(prof, InMemoryBackend()))

    return store, make(), make()


def test_stale_instance_cannot_resurrect_rule_or_preset(tmp_path):
    store, a, b = _two_panels(tmp_path)
    try:
        # A deletes the always-allow rule, tightens the
        # preset, and resets onboarding.
        a.profile.standing_rules = []
        a.profile.autonomy_preset = "cautious"
        a.onboarded = False
        a.save()
        disk = store.load("Test User")
        assert disk.standing_rules == []
        assert disk.autonomy_preset == "cautious"

        # B is stale (still holds the rule/preset/onboarded)
        # and saves an unrelated setting.
        assert [r.id for r in b.profile.standing_rules] == [
            "rule-alpha"]
        b.update_settings({"cloud.queue_enabled": False})

        disk = store.load("Test User")
        assert disk.standing_rules == [], \
            "deleted always-allow rule resurrected"
        assert disk.autonomy_preset == "cautious"
        assert disk.settings.get("onboarded") is False
        assert disk.settings.get("cloud.queue_enabled") is False
        # B's own live view is honest after the merge too.
        assert b.profile.standing_rules == []
        assert b.profile.autonomy_preset == "cautious"
        assert b.onboarded is False
    finally:
        a.close()
        b.close()


def test_disk_added_rule_folds_in_and_local_add_stands(tmp_path):
    from friday.profile.model import StandingRule
    store, a, b = _two_panels(tmp_path)
    try:
        a.profile.standing_rules.append(StandingRule(
            id="rule-beta", toggle="files",
            action_pattern="read:*"))
        a.save()
        # B adds its own rule without seeing A's.
        b.profile.standing_rules.append(StandingRule(
            id="rule-gamma", toggle="browser",
            action_pattern="open:*"))
        b.save()
        ids = {r.id for r in store.load(
            "Test User").standing_rules}
        assert ids == {"rule-alpha", "rule-beta", "rule-gamma"}
        # B then deletes alpha; A's stale save must not
        # resurrect it either (deletion wins both ways).
        b.profile.standing_rules = [
            r for r in b.profile.standing_rules
            if r.id != "rule-alpha"]
        b.save()
        a.update_settings({"cloud.queue_enabled": True})
        ids = {r.id for r in store.load(
            "Test User").standing_rules}
        assert ids == {"rule-beta", "rule-gamma"}
    finally:
        a.close()
        b.close()


def test_closed_panel_stores_are_typed_and_close_is_clean(
        tmp_path):
    from friday.sqlite_guard import StoreClosedError
    _store, a, b = _two_panels(tmp_path)
    a.close()
    a.close()
    assert a.close_errors == []
    with pytest.raises(StoreClosedError):
        a.memory.counts()
    with pytest.raises(StoreClosedError):
        a.scheduler.list()
    with pytest.raises(StoreClosedError):
        a.cloud_queue.status_view()
    # Closing one panel must not close another live panel's
    # stores through shared references (unbounded graph walk).
    assert b.memory.counts() is not None
    assert b.scheduler.list() is not None
    b.close()
    assert b.close_errors == []


# ------------------------------------------- panel HTTP final states
def test_panel_jobs_memory_queue_backup_restore_final_state(
        tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.hardening.core import restore_profile

    _store, panel, other = _two_panels(tmp_path)
    other.close()
    try:
        with TestClient(
                create_jarvis_api(api_key="", panel=panel),
                raise_server_exceptions=False) as client:
            health = client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["status"] in (
                "ok", "degraded", "paused")

            job = client.post("/api/panel/jobs", json={
                "goal": "prod3a scheduled summary",
                "toggle": "files", "kind": "once",
                "run_at": time.time() + 86400})
            assert job.status_code == 200, job.text
            job_id = job.json()["job"]["id"]

            mem = client.post("/api/panel/memory", json={
                "kind": "fact",
                "text": "prod3a backup fact survives restore"})
            assert mem.status_code == 200, mem.text

            queued = client.post("/api/panel/queue", json={
                "goal": "prod3a offline queued task",
                "idempotency_key": "prod3a-queue-1"})
            assert queued.status_code == 200, queued.text
            # Offline/not configured: stays local, says so.
            assert queued.json()["sync"]["status"] in (
                "not_configured", "blocked")

            backup = client.get("/api/panel/profiles/backup")
            assert backup.status_code == 200, backup.text
            payload = backup.json()
            assert payload.get("content_base64")
            archive = tmp_path / "backup.zip"
            import base64
            archive.write_bytes(base64.b64decode(
                payload["content_base64"]))

        # Restore into a fresh root: job + memory final state
        # readable from the restored profile's own stores.
        restored_root = tmp_path / "restored"
        result = restore_profile(
            archive, restored_root, on_collision="rename")
        restored_dir = restored_root / result["folder"]
        assert restored_dir.is_dir(), result
        sched = _scheduler(restored_dir,
                           lambda j: {"status": "done"})
        try:
            goals = {j.id: j.goal
                     for j in sched.list(include_done=True)}
            assert goals.get(job_id) == \
                "prod3a scheduled summary"
        finally:
            sched.close()
        from friday.brain.memory import ProfileMemory
        memory = ProfileMemory(restored_dir)
        try:
            found = memory.search("prod3a backup fact")
            assert found, "restored memory lost the fact"
        finally:
            memory.close()
    finally:
        panel.close()

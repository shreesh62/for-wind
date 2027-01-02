"""prod31-a holdouts: boot/state audit, next ring.

Reproduced on 686d89f7 first: the linked/wrong-type
heal ring had not reached the state files without a
state suffix or outside the profile root. The
.agent-identity token (dotfile, invisible to the panel
sweep and doctor) adopted a foreign profile's identity
through a symlink/hardlink, defeating checkpoint
binding, while a folder/FIFO/socket, broken link,
empty file (SIGKILL between create and write) or
corrupt text minted a per-process identity every boot
and stranded every checkpoint silently (a FIFO hung
boot). The kernel event log refused a link/wrong type
forever, degrading health with no recovery. A
hardlinked daemon.log was appended through and its
oversized-cap truncation rewrote the victim at its
other name; folder/FIFO logs raised or hung. A
hardlinked control command (queue or legacy slot) and
a symlinked legacy control.json imported and executed
a foreign kill/pause; a wrong-type control.d lost
commands raw. A linked lock leaf and a linked
pause/kill marker wedged persist/resume forever with
boot and doctor silent (both stay fail-closed; only
the visibility was missing). The audit trail and
toast queue fail-closed link contract stands, as does
the ledger/scheduler heal.

Fix shape: the shared linked/wrong-type quarantine
wired into identity (plus corrupt/empty token
quarantine and a lock-serialised exactly-once mint),
the event log, daemon log/backups and control queue
folder; linked control commands refused at claim;
boot/doctor notices for linked lock leaves and
safety markers. Synthetic tmp data only; voice off
(TinyASR-only, no whisper), no PC, no sends, no
secrets.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv(
        "JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _link(kind, src, dst):
    try:
        if kind == "symlink":
            os.symlink(src, dst)
        else:
            os.link(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("links unavailable")


def _fifo(path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no mkfifo on this platform")
    os.mkfifo(path)


def _socket(path):
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.bind(str(path))
    except OSError:
        pytest.skip("unix sockets unavailable")
    return sock


def _corrupt_copies(folder, name):
    return list(folder.glob(name + ".corrupt-*"))


_FOREIGN_TOKEN = "a" * 32


def _damage(path, kind, outside):
    if kind in ("symlink", "hardlink"):
        _link(kind, outside, path)
    elif kind == "dir":
        path.mkdir()
    elif kind == "fifo":
        _fifo(path)
    elif kind == "socket":
        return _socket(path)
    elif kind == "broken":
        try:
            os.symlink(path.parent / "nope", path)
        except (OSError, NotImplementedError):
            pytest.skip("links unavailable")
    elif kind == "empty":
        path.write_text("", encoding="utf-8")
    elif kind == "corrupt":
        path.write_text("not hex!!", encoding="utf-8")
    elif kind == "oversized":
        path.write_text("b" * 100000, encoding="utf-8")
    return None


# -- .agent-identity: heal, never adopt foreign --

@pytest.mark.parametrize("kind", [
    "symlink", "hardlink", "dir", "fifo", "socket",
    "broken", "empty", "corrupt", "oversized"])
def test_identity_damage_heals_exactly_once(tmp_path, kind):
    from friday.brain.agents import CheckpointStore
    outside = tmp_path / "foreign-id"
    outside.write_text(_FOREIGN_TOKEN, encoding="utf-8")
    folder = tmp_path / "mine"
    folder.mkdir()
    sock = _damage(folder / ".agent-identity", kind, outside)
    try:
        store = CheckpointStore(folder)
        assert store.identity_recovery
        assert store.identity_error == ""
        foreign_hash = hashlib.sha256(
            _FOREIGN_TOKEN.encode("utf-8")).hexdigest()
        assert store._identity != foreign_hash
        ref = store.create("mine goal")
        again = CheckpointStore(folder)
        assert again._identity == store._identity
        assert again.identity_recovery == ""
        assert again.get(ref)["identity_match"] is True
        assert len(_corrupt_copies(
            folder, ".agent-identity")) == 1
        assert outside.read_text(
            encoding="utf-8") == _FOREIGN_TOKEN
        token = (folder / ".agent-identity").read_text(
            encoding="utf-8")
        assert token != _FOREIGN_TOKEN
        assert len(token) == 32
    finally:
        if sock is not None:
            sock.close()


def test_identity_editor_encoded_token_salvages(tmp_path):
    from friday.brain.agents import CheckpointStore
    folder = tmp_path / "mine"
    folder.mkdir()
    token = "c" * 32
    (folder / ".agent-identity").write_bytes(
        token.encode("utf-16"))
    store = CheckpointStore(folder)
    assert store._identity == hashlib.sha256(
        token.encode("utf-8")).hexdigest()
    assert store.identity_recovery == ""
    assert not _corrupt_copies(folder, ".agent-identity")


def test_identity_foreign_checkpoint_does_not_resume(
        tmp_path):
    from friday.brain.agents import CheckpointStore
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / ".agent-identity").write_text(
        _FOREIGN_TOKEN, encoding="utf-8")
    foreign_store = CheckpointStore(foreign)
    ref = foreign_store.create("foreign goal")
    foreign_store._conn.execute(
        "PRAGMA wal_checkpoint(TRUNCATE)")
    foreign_store._conn.close()
    mine = tmp_path / "mine"
    mine.mkdir()
    _link("hardlink", foreign / ".agent-identity",
          mine / ".agent-identity")
    # Same brain.db copied in, token only via the alias:
    # the alias heals aside, so the foreign checkpoint
    # strands instead of resuming under a stolen identity.
    import shutil
    shutil.copyfile(foreign / "brain.db", mine / "brain.db")
    store = CheckpointStore(mine)
    assert store.get(ref)["identity_match"] is False


# -- kernel event log: heal like the ledger --

@pytest.mark.parametrize("kind", [
    "symlink", "hardlink", "dir", "fifo", "socket",
    "broken"])
def test_event_log_damage_heals(tmp_path, kind):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    outside = tmp_path / "foreign.jsonl"
    outside.write_text(
        '{"foreign": true}\n', encoding="utf-8")
    folder = tmp_path / "kernel-memory"
    folder.mkdir()
    path = folder / "events.jsonl"
    sock = _damage(path, kind, outside)
    try:
        store = EventStore(str(path))
        assert "not a regular file" in store.last_recovery
        assert store.scan_corrupt() == 0
        store.append(make_event(
            "goal.created", "test", 1, {"mine": True}))
        again = EventStore(str(path))
        assert again.last_recovery == ""
        events = list(again.replay())
        assert [e.event_type for e in events] == [
            "goal.created"]
        assert len(_corrupt_copies(
            folder, "events.jsonl")) == 1
        assert outside.read_text(
            encoding="utf-8") == '{"foreign": true}\n'
    finally:
        if sock is not None:
            sock.close()


def test_event_log_midrun_hardlink_swap_heals(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    path = tmp_path / "events.jsonl"
    store = EventStore(str(path))
    store.append(make_event("goal.created", "test", 1, {}))
    outside = tmp_path / "foreign.jsonl"
    outside.write_text(
        '{"foreign": true}\n', encoding="utf-8")
    path.unlink()
    _link("hardlink", outside, path)
    store.append(make_event("goal.done", "test", 2, {}))
    assert "not a regular file" in store.last_recovery
    assert [e.event_type for e in store.replay()] == [
        "goal.done"]
    assert outside.read_text(
        encoding="utf-8") == '{"foreign": true}\n'


# -- daemon log: never write/truncate through an alias --

@pytest.mark.parametrize("kind", [
    "symlink", "hardlink", "dir", "fifo", "socket"])
def test_daemon_log_damage_heals(tmp_path, kind):
    from friday.daemon.logs import (
        close_daemon_logging, setup_daemon_logging)
    logs = tmp_path / "logs"
    logs.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text(
        "VICTIM-" + "x" * 5000, encoding="utf-8")
    sock = _damage(logs / "daemon.log", kind, victim)
    try:
        logger = setup_daemon_logging(
            logs, max_bytes=1024, backups=2)
        logger.warning("hello-marker-123")
        for handler in logger.handlers:
            handler.flush()
        recovery = getattr(
            logger, "_jarvis_log_recovery", "")
        close_daemon_logging()
        assert "daemon.log was not a regular file" \
            in recovery
        assert victim.read_text(
            encoding="utf-8").startswith("VICTIM-")
        assert victim.stat().st_size == 5007
        assert "hello-marker-123" in (
            logs / "daemon.log").read_text(
                encoding="utf-8")
        assert len(_corrupt_copies(
            logs, "daemon.log")) == 1
        # Second setup: settled, no new quarantine.
        logger = setup_daemon_logging(
            logs, max_bytes=1024, backups=2)
        assert getattr(
            logger, "_jarvis_log_recovery", "") == ""
        close_daemon_logging()
        assert len(_corrupt_copies(
            logs, "daemon.log")) == 1
    finally:
        if sock is not None:
            sock.close()
        close_daemon_logging()


def test_daemon_log_backup_hardlink_and_dir_file(
        tmp_path):
    from friday.daemon.logs import (
        close_daemon_logging, setup_daemon_logging)
    # log_dir itself standing as a file heals.
    logs = tmp_path / "logs"
    logs.write_text("blocker", encoding="utf-8")
    logger = setup_daemon_logging(logs)
    logger.warning("after-dir-heal")
    for handler in logger.handlers:
        handler.flush()
    close_daemon_logging()
    assert (logs / "daemon.log").is_file()
    # Hardlinked backup is quarantined, victim intact.
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM-" + "y" * 5000,
                      encoding="utf-8")
    _link("hardlink", victim, logs / "daemon.log.1")
    logger = setup_daemon_logging(
        logs, max_bytes=1024, backups=2)
    recovery = getattr(logger, "_jarvis_log_recovery", "")
    close_daemon_logging()
    assert "daemon.log.1 was not a regular file" in recovery
    assert victim.stat().st_size == 5007


# -- daemon control: linked commands never execute --

class _Panel:
    paused = False

    def __init__(self, folder):
        self.profile_dir = folder


def _daemon(tmp_path):
    from friday.daemon.core import JarvisDaemon
    state = tmp_path / "daemon"
    state.mkdir(exist_ok=True)
    daemon = JarvisDaemon(_Panel(tmp_path), state_dir=state)
    dispatched = []
    daemon._dispatch_control = dispatched.append
    return daemon, state, dispatched


@pytest.mark.parametrize("kind", [
    "queue-hardlink", "queue-symlink",
    "legacy-hardlink", "legacy-symlink"])
def test_linked_control_command_refused(tmp_path, kind):
    daemon, state, dispatched = _daemon(tmp_path)
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({
        "action": "pause", "source": "foreign",
        "ts": time.time(), "id": "foreign1"}),
        encoding="utf-8")
    if kind.startswith("queue"):
        queue = state / "control.d"
        queue.mkdir()
        dst = queue / "0000000000001-abc.json"
    else:
        dst = state / "control.json"
    _link(kind.rsplit("-", 1)[1], foreign, dst)
    daemon._control_tick()
    daemon._control_tick()
    assert dispatched == []
    assert any("linked" in entry.get("error", "")
               for entry in daemon.errors)
    assert foreign.exists()


def test_genuine_control_command_exactly_once(tmp_path):
    from friday.daemon.core import write_control_request
    daemon, state, dispatched = _daemon(tmp_path)
    write_control_request(state, "pause", source="test")
    daemon._control_tick()
    daemon._control_tick()
    assert [d["action"] for d in dispatched] == ["pause"]


@pytest.mark.parametrize("kind", ["file", "fifo", "hardlink"])
def test_control_queue_dir_wrong_type_heals(
        tmp_path, kind):
    from friday.daemon.core import write_control_request
    state = tmp_path / "daemon"
    state.mkdir()
    queue = state / "control.d"
    if kind == "file":
        queue.write_text("blocker", encoding="utf-8")
    elif kind == "fifo":
        _fifo(queue)
    else:
        victim = tmp_path / "victim"
        victim.write_text("blocker", encoding="utf-8")
        _link("hardlink", victim, queue)
    path = write_control_request(state, "pause")
    assert path.is_file()
    assert queue.is_dir()
    if kind == "hardlink":
        # ensure_state_dir unlinks the alias name; the
        # other name keeps the data, no copy needed.
        assert (tmp_path / "victim").read_text(
            encoding="utf-8") == "blocker"
    else:
        assert len(_corrupt_copies(
            state, "control.d")) == 1


def test_control_queue_symlink_dir_refusal_stands(
        tmp_path):
    from friday.daemon.core import write_control_request
    state = tmp_path / "daemon"
    state.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        os.symlink(outside, state / "control.d")
    except (OSError, NotImplementedError):
        pytest.skip("links unavailable")
    with pytest.raises(OSError):
        write_control_request(state, "pause")
    assert list(outside.iterdir()) == []


# -- scheduler exactly-once across instances/restart --

def test_scheduler_due_job_fires_exactly_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    ran = []

    def make():
        gate = ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless"))
        return Scheduler(
            tmp_path, gate,
            runner=lambda job: ran.append(job.goal)
            or {"status": "done"},
            clock=lambda: 1700000000.0)

    first = make()
    first.create(Job(goal="mine", kind="once",
                     run_at=1700000010))
    second = make()
    try:
        first.run_due(1700000100.0)
        second.run_due(1700000100.0)
        first.run_due(1700000100.0)
    finally:
        first.close()
        second.close()
    assert ran == ["mine"]
    third = make()
    try:
        assert third.run_due(1700000100.0) == []
    finally:
        third.close()
    assert ran == ["mine"]


# -- combined offline boot twice + doctor --

def _panel_root(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    ProfileStore(root).save(Profile(
        user_name="Hal", autonomy_preset="limitless"))
    return root


def _panel(root):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    return PanelState(store=ProfileStore(root))


def test_panel_kernel_offline_boot_twice_combined(
        tmp_path):
    from friday.api.server import _build_kernel
    from friday.daemon.logs import (
        close_daemon_logging, setup_daemon_logging)
    from friday.hardening.doctor import _profile_facts
    root = _panel_root(tmp_path)
    panel = _panel(root)
    folder = panel.profile_dir
    assert panel.persist_inbox() is True
    panel.close()
    outside = tmp_path / "outside.bin"
    outside.write_text(_FOREIGN_TOKEN, encoding="utf-8")
    # Identity + event log + toast queue hardlinked,
    # inbox lock hardlinked, pause marker symlinked.
    for target in (
            folder / ".agent-identity",
            folder / "kernel-memory" / "events.jsonl",
            folder / "deferred-toasts.json",
            folder / "approvals-tasks.json.lock"):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            target.unlink()
        _link("hardlink", outside, target)
    try:
        os.symlink(outside, folder / "pause.state")
    except (OSError, NotImplementedError):
        pytest.skip("links unavailable")
    logs = folder / "daemon" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM-" + "x" * 5000,
                      encoding="utf-8")
    if (logs / "daemon.log").exists():
        (logs / "daemon.log").unlink()
    _link("hardlink", victim, logs / "daemon.log")
    # Doctor names the lock leaf + identity token.
    facts = _profile_facts(folder)
    notices = facts.get("install", {}).get(
        "degraded_notices", [])
    assert any(".agent-identity" in note
               for note in notices), notices
    assert any("approvals-tasks.json.lock" in note
               and "removed manually" in note
               for note in notices), notices
    for boot in (1, 2):
        panel = _panel(root)
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health().get("status") in (
                "ok", "degraded")
            assert panel.profile.user_name == "Hal"
            assert panel.profile.is_enabled(
                "voice_listening") is False
            assert panel.paused is True
            # Linked lock leaf stays fail-closed.
            assert panel.persist_inbox() is False
            joined = "\n".join(panel.degraded_notices)
            assert "approvals-tasks.json.lock is a link" \
                in joined
            assert "pause.state is a link" in joined
            if boot == 1:
                assert ".agent-identity was not a " \
                    "usable regular file" in joined
                assert "events.jsonl was not a " \
                    "regular file" in joined
                # Toast queue fail-closed stands.
                assert "toast queue was a link" in joined
            logger = setup_daemon_logging(
                logs, max_bytes=1024, backups=2)
            logger.warning("boot-marker")
            for handler in logger.handlers:
                handler.flush()
            close_daemon_logging()
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
            close_daemon_logging()
    assert len(_corrupt_copies(
        folder, ".agent-identity")) == 1
    assert len(_corrupt_copies(
        folder / "kernel-memory", "events.jsonl")) == 1
    assert len(_corrupt_copies(logs, "daemon.log")) == 1
    # Toast link never healed aside.
    assert not _corrupt_copies(
        folder, "deferred-toasts.json")
    assert outside.read_text(
        encoding="utf-8") == _FOREIGN_TOKEN
    assert victim.stat().st_size == 5007
    assert "whisper" not in sys.modules


def test_hard_kill_heals_land_exactly_once(tmp_path):
    if os.name != "posix":
        pytest.skip("hard-kill shape is POSIX")
    folder = tmp_path / "profile"
    folder.mkdir()
    outside = tmp_path / "outside.bin"
    outside.write_text(_FOREIGN_TOKEN, encoding="utf-8")
    _link("hardlink", outside, folder / ".agent-identity")
    _link("hardlink", outside, folder / "events.jsonl")
    logs = folder / "logs"
    logs.mkdir()
    _link("hardlink", outside, logs / "daemon.log")
    repo = Path(__file__).resolve().parents[2]
    child = (
        "import os, signal, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "folder = Path(sys.argv[2])\n"
        "from friday.brain.agents import CheckpointStore\n"
        "store = CheckpointStore(folder)\n"
        "print(store.create('mine goal'), flush=True)\n"
        "from friday.events.event import make_event\n"
        "from friday.events.store import EventStore\n"
        "EventStore(str(folder / 'events.jsonl')).append(\n"
        "    make_event('goal.created', 'test', 1, {}))\n"
        "from friday.daemon.logs import (\n"
        "    setup_daemon_logging)\n"
        "logger = setup_daemon_logging(folder / 'logs')\n"
        "logger.warning('child-marker')\n"
        "[h.flush() for h in logger.handlers]\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n")
    env = dict(os.environ)
    env.update({
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL": "1",
        "JARVIS_DRY_RUN": "1",
        "JARVIS_NO_SURFACE": "1",
        "JARVIS_DISABLE_VOICE_AUTOSTART": "1",
    })
    proc = subprocess.run(
        [sys.executable, "-c", child, str(repo),
         str(folder)],
        env=env, capture_output=True, text=True,
        encoding="utf-8", timeout=120)
    assert proc.returncode == -9, proc.stderr[-2000:]
    ref = proc.stdout.strip().splitlines()[-1]
    from friday.brain.agents import CheckpointStore
    from friday.events.store import EventStore
    for boot in (1, 2):
        store = CheckpointStore(folder)
        assert store.get(ref)["identity_match"] is True
        events = list(EventStore(
            str(folder / "events.jsonl")).replay())
        assert [e.event_type for e in events] == [
            "goal.created"]
    assert len(_corrupt_copies(
        folder, ".agent-identity")) == 1
    assert len(_corrupt_copies(
        folder, "events.jsonl")) == 1
    assert len(_corrupt_copies(
        logs, "daemon.log")) == 1
    assert outside.read_text(
        encoding="utf-8") == _FOREIGN_TOKEN


def test_voice_off_tinyasr_only_no_whisper():
    voice_dir = Path(__file__).resolve().parents[2] \
        / "friday" / "voice"
    sources = sorted(voice_dir.glob("*.py"))
    assert sources
    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sources)
    assert "whisper" not in combined.lower()
    assert (voice_dir / "tinyasr.py").exists()
    assert "whisper" not in sys.modules

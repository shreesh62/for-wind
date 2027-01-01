"""prod2-a holdouts: production final-output audit lane A.

Reproduced first on base cd6958ae:
(1) deferred toast queue was in-memory only: a restart
    while paused/killed/quiet lost every held toast
    (residuals-20261229), daemon/conversation kill-reset
    never flushed held toasts, and quiet ending flushed
    nothing until the next notice.
(2) pending-conversation.json corrupted AFTER load was
    silently overwritten by the next save, destroying
    the only copy (residuals-20261229); a valid external
    write was likewise overwritten away.
(3) memory import accepted an explicit future/corrupt
    export version (99, "2", true) and imported it as
    v2, reporting success on a half-understood snapshot.

Final end states only: subprocess/HTTP/files/process
state, exactly-once counts, quarantined bytes intact.
Synthetic tmp data; no PC/voice/sends/secrets.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SECRET = "nvapi-" + "x" * 24
ROOT = Path(__file__).resolve().parents[2]


def _lane(state, calls, queue_path=None, **kw):
    from friday.presence import PresenceSnapshot
    from friday.toast import ToastLane

    def backend(title, body, app_id):
        calls.append((title, body))
        return True, "handed to Windows notification manager"

    defaults = dict(
        enabled_fn=lambda: state.get("enabled", True),
        kill_fn=lambda: state.get("kill", False),
        paused_fn=lambda: state.get("paused", False),
        presence_fn=lambda: PresenceSnapshot(
            fullscreen=state.get("quiet", False),
            mic_in_use=False, camera_in_use=False,
            notification_state="accepts"),
        backend=backend, platform="win32",
        queue_path=queue_path)
    defaults.update(kw)
    return ToastLane(**defaults)


# ------------------------------------------------- toast durability
def test_deferred_toasts_survive_restart_exactly_once(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    calls = []
    lane = _lane({"paused": True}, calls, queue)
    assert lane.send("alpha held").status == "deferred"
    assert lane.send("beta held", "body").status == "deferred"
    assert lane.send("alpha held").status == "deferred"
    on_disk = json.loads(queue.read_text(encoding="utf-8"))
    assert on_disk["entries"] == [
        ["alpha held", ""], ["beta held", "body"]]
    # Restart: new lane, still paused, queue stands.
    lane2 = _lane({"paused": True}, calls, queue)
    assert lane2.deferred_count == 2
    assert lane2.flush_deferred()[0].status == "deferred"
    assert calls == []
    # Resume in a third process-life: exactly once, in order.
    state = {"paused": False}
    lane3 = _lane(state, calls, queue)
    assert [r.status for r in lane3.flush_deferred()] == [
        "submitted", "submitted"]
    assert [t for t, _b in calls] == ["alpha held", "beta held"]
    assert json.loads(queue.read_text(
        encoding="utf-8"))["entries"] == []
    lane4 = _lane(state, calls, queue)
    assert lane4.deferred_count == 0
    assert lane4.flush_deferred() == []
    assert len(calls) == 2


def test_deferred_overflow_and_secret_survive_restart(tmp_path):
    queue = tmp_path / "q.json"
    calls = []
    lane = _lane({"quiet": True}, calls, queue, max_deferred=2)
    lane.send("one")
    lane.send("two")
    lane.send(f"key {SECRET}")
    lane.send("four")
    assert SECRET not in queue.read_text(encoding="utf-8")
    lane2 = _lane({}, calls, queue, max_deferred=2)
    assert lane2.deferred_count == 4
    results = lane2.flush_deferred()
    assert [r.status for r in results] == ["submitted"] * 3
    assert "2 more" in calls[2][1]
    assert SECRET not in repr(calls)


def test_corrupt_toast_queue_quarantined_not_overwritten(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    blob = '{"version": 1, "entries": BROKEN'
    queue.write_text(blob, encoding="utf-8")
    calls = []
    lane = _lane({"paused": True}, calls, queue)
    assert lane.deferred_count == 0
    assert "corrupt" in lane.persistence_error
    kept = [p for p in tmp_path.iterdir()
            if ".corrupt-" in p.name]
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == blob
    # Next defer writes a fresh queue; quarantine intact.
    assert lane.send("fresh held").status == "deferred"
    assert kept[0].read_text(encoding="utf-8") == blob
    assert _lane({"paused": True}, calls,
                 queue).deferred_count == 1


@pytest.mark.parametrize("blob", [
    '{"version": 99, "entries": []}',
    '{"version": 1, "entries": "nope"}',
    '{"version": 1, "entries": [[1, 2]]}',
    '{"version": 1, "entries": [], "overflow": -3}',
    '["not", "an", "object"]',
])
def test_malformed_toast_queue_shapes_quarantined(tmp_path, blob):
    queue = tmp_path / "q.json"
    queue.write_text(blob, encoding="utf-8")
    lane = _lane({}, [], queue)
    assert lane.deferred_count == 0
    assert "corrupt" in lane.persistence_error
    assert any(".corrupt-" in p.name
               for p in tmp_path.iterdir())


def test_toast_queue_hand_edited_secret_recleaned(tmp_path):
    queue = tmp_path / "q.json"
    queue.write_text(json.dumps({
        "version": 1, "overflow": 0,
        "entries": [[f"key {SECRET}", "body"]]}),
        encoding="utf-8")
    calls = []
    lane = _lane({}, calls, queue)
    assert lane.flush_deferred()[0].status == "submitted"
    assert SECRET not in repr(calls)


def test_toast_persist_failure_is_honest_not_durable(tmp_path):
    # Queue parent as a file at boot: prod19-a recovery
    # supersedes the old persist-failure contract. The
    # blocker is quarantined with bytes preserved, the
    # folder recreated, and the held toast is genuinely
    # durable -- so the detail must NOT claim in-memory
    # only. Genuine persist/lock failures still report
    # in memory only (suite56-a holdouts).
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    calls = []
    state = {"paused": True}
    lane = _lane(state, calls, blocker / "q.json")
    assert lane.state_dir_recovered
    kept = sorted(tmp_path.glob("blocker.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == "x"
    result = lane.send("held")
    assert result.status == "deferred"
    assert "in memory only" not in result.detail
    assert lane.persistence_error == ""
    assert (blocker / "q.json").is_file()
    # Restart while paused: durable queue stands.
    lane2 = _lane(state, calls, blocker / "q.json")
    assert lane2.deferred_count == 1
    state["paused"] = False
    assert lane2.flush_deferred()[0].status == "submitted"
    assert [t for t, _b in calls] == ["held"]
    assert lane2.flush_deferred() == []
    assert [t for t, _b in calls] == ["held"]


def test_toggle_off_drop_is_durable(tmp_path):
    queue = tmp_path / "q.json"
    calls = []
    lane = _lane({"paused": True}, calls, queue)
    lane.send("held")
    lane2 = _lane({"enabled": False}, calls, queue)
    assert lane2.flush_deferred()[0].status == "disabled"
    lane3 = _lane({}, calls, queue)
    assert lane3.deferred_count == 0
    assert lane3.flush_deferred() == []
    assert calls == []


def test_mid_flush_repause_requeue_is_durable(tmp_path):
    queue = tmp_path / "q.json"
    state = {"paused": True}
    calls = []

    def backend(title, body, app_id):
        calls.append(title)
        state["paused"] = True
        return True, "handed to Windows notification manager"

    lane = _lane(state, calls, queue, backend=backend)
    lane.send("one")
    lane.send("two")
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted", "deferred"]
    # Restart while re-paused: only "two" remains held.
    lane2 = _lane(state, calls, queue, backend=backend)
    assert lane2.deferred_count == 1
    state["paused"] = False
    assert lane2.flush_deferred()[0].status == "submitted"
    assert calls == ["one", "two"]


def test_toast_queue_across_subprocesses(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    script = (
        "import sys\n"
        "from friday.toast import ToastLane\n"
        "paused = sys.argv[2] == 'paused'\n"
        "calls = []\n"
        "lane = ToastLane(enabled_fn=lambda: True,\n"
        "    paused_fn=lambda: paused,\n"
        "    backend=lambda t, b, a: calls.append(t) or\n"
        "        (True, 'handed to Windows'),\n"
        "    platform='win32', queue_path=sys.argv[1])\n"
        "if paused:\n"
        "    print(lane.send('subprocess held').status)\n"
        "else:\n"
        "    print([r.status for r in lane.flush_deferred()],"
        " calls)\n")
    env = {**os.environ, "PYTHONPATH": str(ROOT),
           "FRIDAY_DRY_RUN": "1"}
    first = subprocess.run(
        [sys.executable, "-c", script, str(queue), "paused"],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60, env=env,
        cwd=str(ROOT))
    assert first.returncode == 0, first.stderr
    assert "deferred" in first.stdout
    second = subprocess.run(
        [sys.executable, "-c", script, str(queue), "clear"],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60, env=env,
        cwd=str(ROOT))
    assert second.returncode == 0, second.stderr
    assert "submitted" in second.stdout
    assert "subprocess held" in second.stdout
    third = subprocess.run(
        [sys.executable, "-c", script, str(queue), "clear"],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60, env=env,
        cwd=str(ROOT))
    assert "[]" in third.stdout  # exactly once across boots


# --------------------------------------- panel toast final states
def _panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    if not (tmp_path / "test-user").exists():
        try:
            store.create(profile)
        except Exception:
            pass

    def make():
        return PanelState(
            profile=profile, store=store,
            broker=CredentialBroker(
                profile, InMemoryBackend()))
    return make


def test_panel_held_toast_survives_restart_and_resume(
        tmp_path, monkeypatch):
    make = _panel(tmp_path, monkeypatch)
    panel = make()
    panel.paused = True
    assert panel.toast_lane.send(
        "held across restart").status == "deferred"
    queue = panel.profile_dir / "deferred-toasts.json"
    assert queue.is_file()
    # Restart while pause marker persists: still held.
    panel2 = make()
    assert panel2.paused is True
    assert panel2.toast_lane.deferred_count == 1
    calls = []
    panel2.toast_lane.backend = (
        lambda t, b, a: calls.append(t)
        or (True, "handed to Windows notification manager"))
    panel2.toast_lane.platform = "win32"
    # Deterministic presence (run42): this test proves
    # restart+resume, not the host's real desktop state.
    # A quiet Windows runner correctly keeps holding after
    # resume, and a slow real presence probe must not be
    # what the join is waiting on; quiet-hold behaviour
    # is covered by the lane/quiet-end tests.
    from friday.presence import PresenceSnapshot
    panel2.toast_lane.presence_fn = lambda: PresenceSnapshot(
        fullscreen=False, mic_in_use=False,
        camera_in_use=False, notification_state="accepts")
    panel2.paused = False
    panel2._toast_thread.join(timeout=10)
    assert not panel2._toast_thread.is_alive()
    assert calls == ["held across restart"]
    assert panel2.toast_lane.deferred_count == 0
    panel3 = make()
    assert panel3.toast_lane.deferred_count == 0


def test_panel_corrupt_toast_queue_degraded_notice(
        tmp_path, monkeypatch):
    make = _panel(tmp_path, monkeypatch)
    panel = make()
    queue = panel.profile_dir / "deferred-toasts.json"
    queue.write_text("{BROKEN", encoding="utf-8")
    panel2 = make()
    assert any("deferred toast queue was corrupt" in n
               for n in panel2.degraded_notices)
    assert any(".corrupt-" in p.name
               for p in panel2.profile_dir.iterdir())


def test_kill_reset_every_route_flushes_held_toasts():
    from friday.kill_control import reset_kill
    flushed = []

    class Switch:
        tripped = True

        def reset(self):
            self.tripped = False
            return True

    panel = SimpleNamespace(
        kill=Switch(), orb_state=None,
        _flush_deferred_toasts_async=lambda: flushed.append(1))
    verdict = reset_kill(panel)
    assert verdict["reset"] is True
    assert flushed == [1]
    # A reset that does not clear flushes nothing.
    class StuckSwitch:
        tripped = True

        def reset(self):
            return False

    panel.kill = StuckSwitch()
    assert reset_kill(panel)["reset"] is False
    assert flushed == [1]


def test_quiet_end_presence_poll_flushes_held(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.presence import PresenceSnapshot
    panel = PanelState.__new__(PanelState)
    panel._paused_value = False
    panel._toast_pending = False
    calls = []
    state = {"quiet": True}
    lane = _lane(state, calls, tmp_path / "q.json")
    panel.toast_lane = lane
    panel.kill = SimpleNamespace(tripped=False)
    assert lane.send("meeting held").status == "deferred"
    # Still quiet: poll flushes nothing.
    panel._presence_sample = lambda: (None, PresenceSnapshot(
        fullscreen=True, mic_in_use=False,
        camera_in_use=False, notification_state="accepts"))
    view = panel.presence_view()
    assert view["toast"]["deferred"] == 1
    assert calls == []
    # Quiet ends: the poll itself surfaces it exactly once.
    state["quiet"] = False
    panel._presence_sample = lambda: (None, PresenceSnapshot(
        fullscreen=False, mic_in_use=False,
        camera_in_use=False, notification_state="accepts"))
    panel.presence_view()
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert [t for t, _b in calls] == ["meeting held"]
    panel.presence_view()
    assert len(calls) == 1


# ------------------------------------------- pending after load
def _engine(tmp_path):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless",
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile),
        operator=None, kill=SimpleNamespace(tripped=False),
        paused=False, profile_dir=tmp_path,
        surface_status="attached",
        memory=SimpleNamespace(
            add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


def _seed_pending(tmp_path, session="chat", question="which?"):
    data = {session: {
        "kind": "clarify", "question": question,
        "created": time.time(), "intent": "answer",
        "slots": {}, "needs": ["goal"], "ambiguous": "",
        "raw": "hi"}}
    path = tmp_path / "pending-conversation.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_pending_corrupted_after_load_quarantined_on_save(
        tmp_path):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    assert "chat" in engine._pending
    blob = '{"other": BROKEN-ONLY-COPY'
    path.write_text(blob, encoding="utf-8")
    engine._save_pending()
    # Corrupt only-copy preserved, in-memory clarify kept
    # and saved fresh, notice visible.
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_text(encoding="utf-8") == blob
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"
    assert "corrupt" in engine.pending_load_error
    assert "chat" in engine._pending
    # A second save is clean: no re-quarantine churn.
    engine._save_pending()
    assert len([p for p in tmp_path.iterdir()
                if ".corrupt-" in p.name]) == 1


def test_pending_appearing_corrupt_after_empty_load(tmp_path):
    engine = _engine(tmp_path)
    path = tmp_path / "pending-conversation.json"
    path.write_text("not json {{{", encoding="utf-8")
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_text(encoding="utf-8") == "not json {{{"
    assert json.loads(path.read_text(encoding="utf-8")) == {}


def test_pending_valid_external_write_merged_not_lost(tmp_path):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    # Another process adds its own clarify session.
    external = json.loads(path.read_text(encoding="utf-8"))
    external["other"] = {
        "kind": "clarify", "question": "external?",
        "created": time.time(), "intent": "answer",
        "slots": {}, "needs": ["goal"], "ambiguous": "",
        "raw": "yo"}
    path.write_text(json.dumps(external), encoding="utf-8")
    engine._save_pending()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"
    assert saved["other"]["question"] == "external?"
    assert "other" in engine._pending


def test_pending_external_corrupt_quarantine_failure_refuses(
        tmp_path, monkeypatch):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    blob = '{"x": BROKEN'
    path.write_text(blob, encoding="utf-8")
    import friday.atomic_io as atomic_io

    def _boom(src, dst):
        raise OSError("rename refused")

    monkeypatch.setattr(atomic_io, "replace_atomic", _boom)
    engine._save_pending()
    assert path.read_text(encoding="utf-8") == blob
    assert "refusing to overwrite" in engine.last_error
    assert "chat" in engine._pending


def test_pending_unchanged_save_no_quarantine(tmp_path):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    engine._save_pending()
    engine._save_pending()
    assert engine.pending_quarantined == ""
    assert engine.pending_load_error == ""
    assert json.loads(path.read_text(
        encoding="utf-8"))["chat"]["question"] == "which?"


# --------------------------------------------- memory version gate
@pytest.mark.parametrize("version", [99, 3, 0, -1, "2", 2.0,
                                     True, None, [2]])
def test_memory_import_future_or_corrupt_version_refused(
        tmp_path, version):
    from friday.memory_brain import MemoryBrain
    brain = MemoryBrain(tmp_path)
    snapshot = {
        "format": "jarvis-memory-export", "version": version,
        "items": [{"text": "a fact that must not land",
                   "tier": "semantic", "domain": "personal"}]}
    with pytest.raises(ValueError, match="version"):
        brain.import_items(snapshot)
    assert brain.recall("must not land")["items"] == []


def test_memory_export_import_restore_roundtrip(tmp_path):
    from friday.memory_brain import MemoryBrain
    source = MemoryBrain(tmp_path / "a")
    source.remember("kestrel harbour fact", source="test")
    source.remember("second orchard fact", source="test")
    snapshot = source.export_items()
    assert snapshot["version"] == 2
    dest = MemoryBrain(tmp_path / "b")
    first = dest.import_items(snapshot)
    assert first["imported"] == 2
    again = dest.import_items(snapshot)
    assert again["imported"] == 0
    assert again["duplicate"] == 2
    assert dest.recall("kestrel")["items"]
    # Legacy v1 / unversioned snapshots still import.
    legacy = {"format": "jarvis-memory-export", "version": 1,
              "items": [{"text": "legacy walnut fact",
                         "tier": "semantic",
                         "domain": "personal"}]}
    assert dest.import_items(legacy)["imported"] == 1
    unversioned = {"format": "jarvis-memory-export",
                   "items": [{"text": "unversioned cedar fact",
                              "tier": "semantic",
                              "domain": "personal"}]}
    assert dest.import_items(unversioned)["imported"] == 1


# --------------------------- scheduler / cloud / approvals states
def test_scheduler_exactly_once_concurrent_and_restart(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile, ProfileGate
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    runs = []
    lock = threading.Lock()

    def runner(job):
        with lock:
            runs.append(job.id)
        time.sleep(0.02)
        return {"status": "done", "detail": "ok"}

    schedulers = [Scheduler(tmp_path, gate, runner=runner)
                  for _ in range(2)]
    job = schedulers[0].create(Job(
        goal="once only", kind="once",
        run_at=time.time() - 1))
    threads = [threading.Thread(target=s.run_due)
               for s in schedulers * 2]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert runs == [job.id]
    restarted = Scheduler(tmp_path, gate, runner=runner)
    assert restarted.run_due() == []
    assert runs == [job.id]
    assert restarted.notifications()


def test_scheduler_dst_gap_and_fallback_exactly_once():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from friday.brain.scheduler import _next_daily
    ny = ZoneInfo("America/New_York")
    # Spring gap 02:30 -> first valid instant 03:00 EDT,
    # then next day back at 02:30 (no permanent shift).
    ts = _next_daily(
        "02:30",
        datetime(2026, 3, 8, 1, 0, tzinfo=ny).timestamp(),
        "America/New_York")
    assert datetime.fromtimestamp(ts, ny).isoformat() == \
        "2026-03-08T03:00:00-04:00"
    ts = _next_daily("02:30", ts, "America/New_York")
    assert datetime.fromtimestamp(ts, ny).isoformat() == \
        "2026-03-09T02:30:00-04:00"
    # Fall-back 01:30 fires at first occurrence only.
    ts = _next_daily(
        "01:30",
        datetime(2026, 11, 1, 0, 30,
                 tzinfo=ny).timestamp(),
        "America/New_York")
    assert datetime.fromtimestamp(ts, ny).isoformat() == \
        "2026-11-01T01:30:00-04:00"
    ts = _next_daily("01:30", ts, "America/New_York")
    assert datetime.fromtimestamp(ts, ny).isoformat() == \
        "2026-11-02T01:30:00-05:00"


def test_cloud_offline_keeps_work_then_claims_once(tmp_path):
    from friday.cloudqueue import LocalQueue
    from friday.cloudqueue.core import (
        CloudQueueClient, RequestSigner)
    queue = LocalQueue(tmp_path)
    queue.enqueue("offline goal", kind="gui")

    def boom(*args):
        raise ConnectionError("offline")

    client = CloudQueueClient(
        queue, RequestSigner("dev1", lambda: "s" * 32), boom)
    result = client.sync()
    assert result["status"] == "offline"
    assert [t.status for t in queue.list()] == ["queued_local"]
    # Restart: work still there, claimed exactly once.
    queue2 = LocalQueue(tmp_path)
    claimed = queue2.claim_ready_gui()
    assert len(claimed) == 1
    assert queue2.claim_ready_gui() == []
    done = queue2.complete(
        claimed[0].idempotency_key, "done",
        claim_token=claimed[0].claim_token)
    assert done.status == "done"
    assert LocalQueue(tmp_path).list()[0].status == "done"


def test_approvals_http_concurrent_decide_exactly_once(
        tmp_path, monkeypatch):
    make = _panel(tmp_path, monkeypatch)
    panel = make()
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    from fastapi.testclient import TestClient
    approval = Approval(
        id="ap-prod2-a", toggle="terminal",
        action="terminal:echo hi", detail="echo hi")
    approval.binding = exact_approval_binding(
        approval.action, approval.amount, approval.detail,
        toggle=approval.toggle, task_id=approval.task_id,
        approval_id=approval.id,
        expires_at=approval.expires_at,
        created_at=approval.created_at)
    panel._add_approval(approval)
    panel.persist_inbox()
    app = create_jarvis_api(api_key="", panel=panel)
    codes = []

    def decide():
        with TestClient(app) as client:
            codes.append(client.post(
                f"/api/panel/approvals/{approval.id}/decide",
                json={"decision": "deny"}).status_code)

    threads = [threading.Thread(target=decide)
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(codes) == [200, 404, 404, 404]
    assert panel.approvals[approval.id].status == "denied"
    restarted = make()
    assert restarted.approvals[approval.id].status == "denied"


def test_installer_first_run_subprocess_final_state(tmp_path):
    (tmp_path / "packaging").mkdir()
    shutil.copy(ROOT / "packaging" / "first_run.py",
                tmp_path / "packaging" / "first_run.py")
    shutil.copy(ROOT / ".env.example",
                tmp_path / ".env.example")
    env = {k: v for k, v in os.environ.items()
           if "DRY" not in k}
    env.pop("REMOTE_API_KEY", None)

    def run():
        return subprocess.run(
            [sys.executable,
             str(tmp_path / "packaging" / "first_run.py"),
             "--no-input"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120,
            env=env)

    def panel_key():
        for line in (tmp_path / ".env").read_text(
                encoding="utf-8").splitlines():
            if line.startswith("REMOTE_API_KEY="):
                return line.split("=", 1)[1]
        return ""

    first = run()
    key1 = panel_key()
    # Key generated and strong; exit may honestly report
    # missing Chrome/deps on this host, never fake-ready.
    assert len(key1) >= 32
    assert "Generated REMOTE_API_KEY" in first.stdout
    second = run()
    assert panel_key() == key1  # rerun keeps existing key
    assert "Generated REMOTE_API_KEY" not in second.stdout
    # Weak key replaced, unrelated lines preserved.
    (tmp_path / ".env").write_text(
        "REMOTE_API_KEY=password123\nCUSTOM_FLAG=keepme\n",
        encoding="utf-8")
    run()
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "password123" not in text
    assert "CUSTOM_FLAG=keepme" in text
    assert len(panel_key()) >= 32

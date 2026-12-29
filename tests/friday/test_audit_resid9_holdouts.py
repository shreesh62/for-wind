"""Audit resid9 holdouts: consequential pass-only excepts,
unbounded long-lived collections, remaining NaN clamps.

Each test pins the old failure mode: a delete that silently
left a secret live, a notification failure nobody heard about,
collections that grew for the daemon's lifetime, and corrupt
confidence scoring as perfect.
"""
from __future__ import annotations

import json
import logging
import math
import time
from types import SimpleNamespace

import pytest

from friday.brain.scheduler import Scheduler
from friday.deliberation.decision_point import DecisionPoint
from friday.deliberation.preference_resolver import PreferenceResolver
from friday.human.unknown_ui import UnknownUiHook
from friday.profile.autonomy import ProfileGate
from friday.profile.credentials import CredentialBroker, InMemoryBackend
from friday.profile.model import Profile
from friday.safety.vault import SecretVault


class _StickyBackend(InMemoryBackend):
    """Keychain whose delete silently does nothing (locked /
    erroring backend that reports no error to the caller)."""

    def delete(self, service, username):
        return False


def test_broker_delete_that_does_not_take_keeps_handle():
    backend = _StickyBackend()
    broker = CredentialBroker(Profile(), backend=backend)
    handle = broker.store("example.com", "u", "pw-value")
    # Old behaviour: returned based on legacy delete, dropped
    # the handle, secret orphaned but still live in keychain.
    assert broker.delete(handle) is False
    assert broker.get_handle(handle.id) is not None
    assert broker.presence(handle) is True
    assert broker.audit[-1].action == "delete_failed"
    assert "pw-value" not in json.dumps(
        [e.to_dict() for e in broker.audit])


def test_broker_delete_verified_absent_still_works():
    broker = CredentialBroker(Profile(), backend=InMemoryBackend())
    handle = broker.store("example.com", "u", "pw-value")
    assert broker.delete(handle) is True
    assert broker.get_handle(handle.id) is None


def test_broker_rotate_logs_undeleted_legacy_copy(caplog):
    backend = _StickyBackend()
    broker = CredentialBroker(Profile(), backend=backend)
    handle = broker.store("example.com", "u", "old-pw")
    # Plant a legacy (unscoped) copy of the old value.
    backend.set("example.com", "u", "old-pw")
    with caplog.at_level(logging.WARNING,
                         logger="friday.profile.credentials"):
        broker.rotate(handle, "new-pw")
    # The legacy copy could not be deleted: that must be
    # visible, never a silent pass.
    assert any("could not be deleted" in r.message
               for r in caplog.records)
    assert "old-pw" not in caplog.text


def test_secret_vault_delete_raises_when_entry_survives(monkeypatch):
    # Dry-run forbids touching any keyring (even a fake), so
    # leave it explicitly; the fake below is the only backend.
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    vault = SecretVault.__new__(SecretVault)
    vault._service = "friday-test"
    vault._store = {}
    vault._backend = "keyring"

    class _Keyring:
        def delete_password(self, service, key):
            raise RuntimeError("keychain locked")

        def get_password(self, service, key):
            return "still-here"

    vault._keyring = _Keyring()
    with pytest.raises(RuntimeError, match="still present"):
        vault.delete("API_KEY")


def test_secret_vault_delete_absent_key_is_noop(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    vault = SecretVault.__new__(SecretVault)
    vault._service = "friday-test"
    vault._store = {}
    vault._backend = "keyring"

    class _Keyring:
        def delete_password(self, service, key):
            raise RuntimeError("no such entry")

        def get_password(self, service, key):
            return None

    vault._keyring = _Keyring()
    assert vault.delete("MISSING") is None


def _scheduler(tmp_path):
    return Scheduler(tmp_path, ProfileGate(Profile()))


def test_scheduler_read_notifications_capped_unread_kept(tmp_path):
    sched = _scheduler(tmp_path)
    unread = sched.add_notification("approval needed", "keep me")
    for i in range(260):
        ref = sched.add_notification(f"done {i}", "")
        sched.mark_read(ref)
    rows = sched._conn.execute(
        "SELECT read, COUNT(*) FROM notifications "
        "GROUP BY read").fetchall()
    counts = {r[0]: r[1] for r in rows}
    assert sched._READ_NOTIFICATIONS_KEPT == 200
    assert counts == {0: 1, 1: 200}
    assert [n["id"] for n in
            sched.notifications(unread_only=True)] == [unread]


def test_scheduler_notification_failure_is_logged(tmp_path, caplog):
    sched = _scheduler(tmp_path)

    def boom(title, body=""):
        raise RuntimeError("db gone")

    sched.add_notification = boom
    with caplog.at_level(logging.ERROR,
                         logger="friday.brain.scheduler"):
        sched._notify_safe("Scheduled task denied: x", "why")
    assert any("notification failed" in r.message
               for r in caplog.records)


def test_unknown_ui_cache_and_spent_capped(tmp_path):
    hook = UnknownUiHook(
        researcher=lambda q: ('Use "Go".', ()),
        cache_path=tmp_path / "cache.json")
    hook._cache_cap = 5
    hook._spent_cap = 7
    for i in range(20):
        hook.lookup(title="App", process="app", layout_hash=str(i),
                    action="click", target=f"Target {i}",
                    labels_seen=["Go"])
    assert len(hook._cache) == 5
    assert len(hook._spent) == 7
    saved = json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))
    assert len(saved) == 5


def test_unknown_ui_expired_cache_entries_pruned_on_load(tmp_path):
    path = tmp_path / "cache.json"
    now = time.time()
    path.write_text(json.dumps({
        "old": {"candidate": "Go", "suggestion": "",
                "sources": [], "learned_at": now - 40 * 86400},
        "new": {"candidate": "Go", "suggestion": "",
                "sources": [], "learned_at": now},
    }), encoding="utf-8")
    hook = UnknownUiHook(researcher=lambda q: ("", ()),
                         cache_path=path, clock=lambda: now)
    assert "old" not in hook._cache
    assert "new" in hook._cache


def _candidate(confidence, ts=None):
    meta = {"confidence": confidence}
    if ts is not None:
        meta["last_verified"] = ts
    return SimpleNamespace(metadata=meta, timestamp=0.0)


def test_preference_corrupt_confidence_never_perfect():
    resolver = PreferenceResolver()
    dp = DecisionPoint(decision_id="d", options=("a", "b"))
    for bad in (float("nan"), float("inf"), "nan", "junk", None):
        best, conf = resolver._evaluate_candidates(
            dp, [_candidate(bad, ts=time.time())])
        assert conf == 0.0, bad
        assert best is None or conf < 0.75
    # A sane candidate still wins over a corrupt one.
    best, conf = resolver._evaluate_candidates(dp, [
        _candidate(float("inf"), ts=time.time()),
        _candidate(0.9, ts=time.time()),
    ])
    assert 0.0 < conf <= 0.9


def test_preference_corrupt_timestamp_does_not_crash():
    resolver = PreferenceResolver()
    dp = DecisionPoint(decision_id="d", options=("a", "b"))
    best, conf = resolver._evaluate_candidates(
        dp, [_candidate(0.9, ts="not-a-time")])
    assert math.isfinite(conf) and conf > 0.0


def test_daemon_prospective_dedupe_set_bounded_to_due():
    from friday.daemon.core import JarvisDaemon

    daemon = JarvisDaemon.__new__(JarvisDaemon)
    daemon.clock = lambda: 1000.0
    daemon.maintenance_state = {}
    daemon._prospective_notified = {f"old-{i}" for i in range(5000)}
    notified = []
    daemon._governed = lambda: True
    daemon._idle_decision = lambda: {"defer": False}
    daemon._sync_memory_state = lambda: {}
    daemon._resume_agents = lambda: {}
    daemon._notify_once = lambda title, body: notified.append(body)
    brain = SimpleNamespace(
        due_prospective=lambda: [{"id": "a", "text": "ring"}],
        sleep_consolidate=lambda: {})
    daemon.panel = SimpleNamespace(
        memory_brain=brain, cloud_queue=None, cloud_client=None,
        hardening=None)
    daemon._maintenance_tick()
    # 5000 stale ids forgotten; only currently-due ids retained.
    assert daemon._prospective_notified == {"a"}
    assert notified == ["ring"]
    # Still due next tick: no duplicate notification.
    daemon._maintenance_tick()
    assert notified == ["ring"]


def test_executor_wait_nan_is_default_pace_not_maximum():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep

    op = HumanOperator.__new__(HumanOperator)
    op.pace = 0.15
    slept = []
    op._sleep = slept.append
    op._cursor_status = lambda *a, **k: None
    op._act(RoutineStep("wait", target="nan"), obs=None, fuzzy=False)
    # was max(0, min(30, nan)) == 30s; wait is chunked so a
    # kill/cancel can land mid-wait, total is what matters.
    assert abs(sum(slept) - 0.3) < 1e-9
    assert all(0 < chunk <= 0.3 for chunk in slept)
    slept.clear()
    op._act(RoutineStep("wait", target="2"), obs=None, fuzzy=False)
    assert abs(sum(slept) - 2.0) < 1e-9

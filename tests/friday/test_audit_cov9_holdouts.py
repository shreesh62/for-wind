"""Audit cov9 holdouts: genuinely-uncovered pure modules.

Targets from the fresh coverage inventory
(docs/audit-coverage-20261223.md): friday/sqlite_guard.py,
friday/_lazy_pyautogui.py and
friday/router/answer_verification.py were imported by no
test directly (only exercised indirectly through callers, so
their edge/error paths were unpinned);
friday/perception/fingerprint{,_monitor}.py were 0% in the
stale snapshot and friday/safety/vault.py 48%. These
exercise real behaviour including edge/error paths, not the
frozen smoke surface.
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
import types
from pathlib import Path
from types import SimpleNamespace as NS

import pytest


# ---------------------------------------------------------------- sqlite_guard

def _make_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (7)")
    conn.commit()
    conn.close()


def test_sqlite_healthy_db_at_uri_hostile_path_not_quarantined(tmp_path):
    """A healthy DB whose path contains %20/?/# must not be
    quarantined: the read-only URI must quote the path, else
    SQLite percent-decodes it, opens a different (missing)
    file, and the guard destroys a healthy store."""
    from friday.sqlite_guard import quarantine_if_corrupt

    import os as _os
    # "?" cannot exist in a Windows filename at all; the
    # other URI-hostile spellings still prove quoting there.
    _names = ("a%20b.db", "a#b.db", "sp ace.db") \
        if _os.name == "nt" else \
        ("a%20b.db", "a?b.db", "a#b.db", "sp ace.db")
    for name in _names:
        path = tmp_path / name
        _make_db(path)
        assert quarantine_if_corrupt(path) is None, name
        assert path.is_file(), name


def test_sqlite_corrupt_and_missing_and_empty(tmp_path):
    from friday.sqlite_guard import quarantine_if_corrupt

    assert quarantine_if_corrupt(tmp_path / "missing.db") is None
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert quarantine_if_corrupt(empty) is None  # sqlite: empty == fresh
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"definitely not sqlite, long enough header..")
    dest = quarantine_if_corrupt(bad)
    assert dest and dest != "unmovable"
    assert not bad.exists() and Path(dest).is_file()
    # Header-valid but truncated/corrupt body also quarantines.
    trunc = tmp_path / "trunc.db"
    _make_db(trunc)
    data = trunc.read_bytes()
    trunc.write_bytes(data[:100])
    assert quarantine_if_corrupt(trunc) not in (None, "unmovable")


def test_sqlite_quarantine_moves_sidecars_and_is_unique(tmp_path):
    from friday.sqlite_guard import quarantine_db_files

    path = tmp_path / "store.db"
    _make_db(path)
    for suffix in ("-wal", "-shm", "-journal"):
        Path(str(path) + suffix).write_bytes(b"sidecar")
    dest = quarantine_db_files(path)
    assert dest and Path(dest).is_file()
    for suffix in ("-wal", "-shm", "-journal"):
        assert Path(dest + suffix).is_file()
        assert not Path(str(path) + suffix).exists()
    assert quarantine_db_files(tmp_path / "gone.db") is None


def test_open_resilient_corrupt_recovers_at_same_path(tmp_path):
    from friday.sqlite_guard import open_resilient

    path = tmp_path / "store.db"
    path.write_bytes(b"garbage garbage garbage garbage")

    def init(conn):
        conn.execute("CREATE TABLE IF NOT EXISTS t (x INTEGER)")

    conn, quarantined, effective = open_resilient(path, init)
    try:
        assert effective == path
        assert quarantined and Path(quarantined).is_file()
        conn.execute("INSERT INTO t VALUES (1)")
        conn.commit()
    finally:
        conn.close()


def test_open_resilient_creates_missing_parent(tmp_path):
    """Missing profile subdir must not silently degrade the
    store to :memory: (session-only data loss)."""
    from friday.sqlite_guard import open_resilient

    path = tmp_path / "profile" / "memory" / "store.db"
    conn, quarantined, effective = open_resilient(
        path, lambda c: c.execute("CREATE TABLE t (x INTEGER)"))
    try:
        assert effective == path and quarantined is None
        assert path.is_file()
    finally:
        conn.close()


def test_open_resilient_init_bug_propagates_and_closes(tmp_path):
    from friday.sqlite_guard import open_resilient

    seen = []

    def init(conn):
        seen.append(conn)
        raise ValueError("init bug, not corruption")

    with pytest.raises(ValueError):
        open_resilient(tmp_path / "s.db", init)
    # Connection must not leak open (Windows rename lock).
    with pytest.raises(sqlite3.ProgrammingError):
        seen[0].execute("SELECT 1")


def test_quarantine_scan_bounds_and_case(tmp_path):
    from friday.sqlite_guard import (
        quarantine_artifacts, quarantine_corrupt_dbs)

    (tmp_path / "a.corrupt-1.db").write_bytes(b"x")
    (tmp_path / "b.corrupt-2.db-wal").write_bytes(b"x")  # sidecar folded
    sub = tmp_path / "memory"
    sub.mkdir()
    (sub / "c.corrupt-3.db").write_bytes(b"x")
    skip = tmp_path / "models"
    skip.mkdir()
    (skip / "d.corrupt-4.db").write_bytes(b"x")
    assert quarantine_artifacts(tmp_path, limit=0) == []
    assert quarantine_artifacts(tmp_path, limit=-3) == []
    assert quarantine_artifacts(tmp_path, limit=math.nan) == []
    found = quarantine_artifacts(tmp_path, limit=1)
    assert len(found) == 1
    all_found = quarantine_artifacts(tmp_path)
    assert len(all_found) == 2
    assert not any("models" in f for f in all_found)

    upper = tmp_path / "UPPER.DB"
    upper.write_bytes(b"garbage garbage garbage")
    hits = quarantine_corrupt_dbs(tmp_path)
    assert any(name == "UPPER.DB" for name, _ in hits)
    assert not upper.exists()


def test_close_store_total_and_idempotent(tmp_path):
    from friday.sqlite_guard import (
        StoreClosedError, _ClosedConnection, close_store)

    path = tmp_path / "s.db"
    _make_db(path)
    raw = sqlite3.connect(str(path))
    store = NS(_conn=raw, conn=None)
    assert close_store(store) is True
    # Typed closed stand-in, never None or the dead
    # connection (prod3-a): use-after-close is a typed
    # StoreClosedError, and the raw handle really closed.
    assert isinstance(store._conn, _ClosedConnection)
    assert store._conn is not raw
    with pytest.raises(sqlite3.ProgrammingError):
        raw.execute("SELECT 1")
    with pytest.raises(StoreClosedError):
        store._conn.execute("SELECT 1")
    store._conn.close()  # double-close stays a no-op
    # Idempotent: already-closed still reports closed, and
    # the typed stand-in survives the second pass.
    assert close_store(store) is True
    assert isinstance(store._conn, _ClosedConnection)
    assert close_store(NS()) is False
    assert close_store(None) is False

    class Raising:
        @property
        def _conn(self):
            raise RuntimeError("boom")

    assert close_store(Raising()) is False  # never raises


# ---------------------------------------------------------------- fingerprint

def _world(elements=(), cls="Win", proc="app", shot="abc"):
    return NS(active_window=NS(class_name=cls, process_name=proc),
              ui_elements=list(elements), screenshot_hash=shot)


def test_fingerprint_no_separator_collision():
    """Component values containing the canonical separators
    must not forge a different environment's digest."""
    from friday.perception.fingerprint import compute_fingerprint

    a = compute_fingerprint(_world(cls="z", proc=""),
                            platform="x|window_kind=y")
    b = compute_fingerprint(_world(cls="y|window_kind=z", proc=""),
                            platform="x")
    assert a.components != b.components
    assert a.digest != b.digest
    # Same for version strings.
    c = compute_fingerprint(_world(), platform="p",
                            capability_version="1|layout_version=2")
    d = compute_fingerprint(_world(), platform="p",
                            capability_version="1", layout_version="2")
    assert c.digest != d.digest


def test_fingerprint_generator_elements_consistent():
    """One-shot iterable ui_elements: a11y and ui fingerprints
    must describe the same elements, not first-consumer-wins."""
    from friday.perception.fingerprint import compute_fingerprint

    elements = (NS(control_type="button", enabled=True)
                for _ in range(3))
    world = NS(active_window=None, ui_elements=elements,
               screenshot_hash="")
    fp = compute_fingerprint(world, platform="win32")
    assert fp.components["a11y_signature"]
    assert fp.ui_fingerprint


def test_fingerprint_enabled_string_and_dict_elements():
    from friday.perception.fingerprint import compute_ui_fingerprint

    disabled = NS(ui_elements=[
        NS(control_type="button", enabled="false"),
        {"control_type": "Button", "enabled": "0"},
        {"control_type": "edit", "enabled": "no"},
    ])
    assert compute_ui_fingerprint(disabled) == ""
    enabled = NS(ui_elements=[{"control_type": "button",
                               "enabled": "true"}])
    assert compute_ui_fingerprint(enabled)


def test_fingerprint_to_dict_json_safe_on_malformed():
    from friday.perception.fingerprint import EnvironmentFingerprint

    fp = EnvironmentFingerprint(digest=b"raw", components="ab",
                                ui_fingerprint=None)
    payload = fp.to_dict()
    json.dumps(payload)  # must not raise
    assert payload["components"] == {}
    assert isinstance(payload["digest"], str)
    assert isinstance(payload["ui_fingerprint"], str)


def test_fingerprint_monitor_publish_failure_retries():
    """If emitting the change fails, the baseline must not
    advance: the next observe re-detects and re-emits, so the
    capabilities-invalidation is not silently lost."""
    from friday.perception.fingerprint_monitor import FingerprintMonitor

    class FlakyKernel:
        def __init__(self):
            self.events = []
            self.fail = True

        def health(self):
            return {"tick": 5}

        def publish_event(self, event):
            if self.fail:
                raise RuntimeError("bus down")
            self.events.append(event)

    kernel = FlakyKernel()
    monitor = FingerprintMonitor()
    monitor.attach(kernel)
    assert monitor.observe("env", _world(), platform="win32") \
        == "first_seen"
    assert monitor.observe("env", _world(cls="Other"),
                           platform="win32") == "error"
    kernel.fail = False
    assert monitor.observe("env", _world(cls="Other"),
                           platform="win32") == "changed"
    assert len(kernel.events) == 2
    assert monitor.observe("env", _world(cls="Other"),
                           platform="win32") == "unchanged"


def test_fingerprint_monitor_bad_bounds_and_tick():
    from friday.perception.fingerprint_monitor import FingerprintMonitor

    for bad in (math.nan, math.inf, None, "lots", -5, 0):
        monitor = FingerprintMonitor(max_environments=bad)
        assert monitor.observe("a", _world()) == "first_seen"
        assert monitor.environment_count == 1

    class WeirdKernel:
        def __init__(self):
            self.events = []

        def health(self):
            return {"tick": math.nan}

        def publish_event(self, event):
            self.events.append(event)

    kernel = WeirdKernel()
    monitor = FingerprintMonitor(max_environments=2)
    monitor.attach(kernel)
    monitor.observe("e", _world(), platform="p")
    assert monitor.observe("e", _world(cls="X"), platform="p") \
        == "changed"
    assert all(e.logical_time >= 1 for e in kernel.events)


# ---------------------------------------------------------------- vault

def _fake_keyring(monkeypatch, *, priority=1, fail_set=False):
    store = {}
    fake = types.ModuleType("keyring")

    class Backend:
        pass

    Backend.priority = priority
    fake.get_keyring = lambda: Backend()

    def set_password(service, key, value):
        if fail_set:
            raise RuntimeError("backend refused")
        store[(service, key)] = value

    fake.set_password = set_password
    fake.get_password = lambda s, k: store.get((s, k))
    fake.delete_password = lambda s, k: store.pop((s, k), None)
    monkeypatch.setitem(sys.modules, "keyring", fake)
    # Both spellings: friday/__init__ mirrors FRIDAY_* to
    # JARVIS_* at import, and the vault honours either.
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    return store


def test_vault_fail_backend_falls_back_to_memory(monkeypatch):
    """keyring's fail backend (priority 0) raises on every
    set; selecting it loses secrets. It must be treated as
    no keychain: session memory, honestly labelled."""
    from friday.safety.vault import SecretVault

    _fake_keyring(monkeypatch, priority=0, fail_set=True)
    vault = SecretVault()
    assert vault._backend == "memory"
    vault.set("api_key", "s3cret")
    assert vault.get("api_key") == "s3cret"
    assert "s3cret" not in repr(vault)


def test_vault_keyring_names_tracked_values_never_shown(monkeypatch):
    from friday.safety.vault import SecretVault

    _fake_keyring(monkeypatch, priority=5)
    vault = SecretVault()
    assert vault._backend == "keyring"
    vault.set("alpha", "value-one")
    vault.set("beta", "value-two")
    assert vault.keys() == ["alpha", "beta"]
    assert "value-one" not in repr(vault)
    assert "keys=2" in repr(vault)
    vault.delete("alpha")
    assert vault.keys() == ["beta"]
    assert vault.get("alpha") is None
    assert vault.has("beta") is True


def test_vault_keyring_set_failure_keeps_secret_in_session(monkeypatch):
    from friday.safety.vault import SecretVault

    _fake_keyring(monkeypatch, priority=5, fail_set=True)
    vault = SecretVault()
    vault.set("token", "abc123")  # must not raise / lose it
    assert vault.get("token") == "abc123"
    assert vault.keys() == ["token"]


def test_vault_memory_roundtrip_empty_and_delete(monkeypatch):
    from friday.safety.vault import SecretVault

    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault()
    # Empty/blank secret values are refused, never stored
    # as a present-but-empty credential.
    with pytest.raises(ValueError):
        vault.set("empty", "")
    assert vault.has("empty") is False
    vault.delete("empty")
    vault.delete("never-existed")  # no-op
    assert vault.get("empty") is None and vault.keys() == []


# ---------------------------------------------------------------- lazy pyautogui

def test_lazy_pyautogui_pending_private_and_retry(monkeypatch):
    from friday._lazy_pyautogui import _LazyPyAutoGUI

    fake = types.ModuleType("pyautogui")
    fake.PAUSE = 0.1
    fake.click = lambda: "clicked"
    monkeypatch.setitem(sys.modules, "pyautogui", fake)

    lazy = _LazyPyAutoGUI()
    lazy.PAUSE = 0.5  # remembered, applied on load
    assert lazy._mod is None
    with pytest.raises(AttributeError):
        lazy._private_probe  # must not load the real module
    assert lazy._mod is None
    assert lazy.click() == "clicked"
    assert fake.PAUSE == 0.5
    lazy.PAUSE = 0.9  # after load: straight through
    assert fake.PAUSE == 0.9

    # Failed load does not poison the proxy or drop pending.
    monkeypatch.setitem(sys.modules, "pyautogui", None)
    lazy2 = _LazyPyAutoGUI()
    lazy2.PAUSE = 7
    with pytest.raises(ImportError):
        lazy2.click
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    assert lazy2.click() == "clicked"
    assert fake.PAUSE == 7


# ------------------------------------------------------- answer_verification
# 598 lines of Decimal money math, live via router/routing.py, with
# no test importing it directly before this file (87% in the stale
# full-suite snapshot was all indirect, through conversation tests).

def test_answer_numbers_indian_grouping_and_multipliers():
    from decimal import Decimal

    from friday.router.answer_verification import numbers_in

    assert numbers_in("pay 1,20,000 or 120,000") == [
        Decimal(120000), Decimal(120000)]
    assert numbers_in("5 lakh and 2.5k and 1 crore") == [
        Decimal(500000), Decimal("2500.0"), Decimal(10000000)]
    assert numbers_in("") == [] and numbers_in(None) == []


def test_answer_arithmetic_precedence_and_div_zero():
    from decimal import Decimal

    from friday.router.answer_verification import solve

    assert solve("calculate 2 + 3 * 4").facts["result"] == Decimal(14)
    assert solve("calculate 5 * -3 + 2").facts["result"] == Decimal(-13)
    assert solve("what is 15 percent of 2,000").facts["result"] \
        == Decimal(300)
    assert solve("calculate 1 / 0") is None  # decline, never crash/inf
    assert solve("tell me a story") is None
    assert solve("") is None and solve(None) is None


def test_answer_business_negative_costs_declined():
    """Negative variable/fixed costs produced break-even of
    -6 customers presented as computed truth. Decline instead."""
    from friday.router.answer_verification import solve

    base = ("business profit: price 1000, variable cost {var}, "
            "fixed costs {fixed}, 10 customers")
    assert solve(base.format(var=-200, fixed=5000)) is None
    assert solve(base.format(var=200, fixed=-5000)) is None
    good = solve(base.format(var=200, fixed=5000))
    assert good.facts["profit"] == 3000
    assert good.facts["break_even_customers"] == 7  # ceil(6.25)


def test_answer_verify_corrects_wrong_and_accepts_right():
    from friday.router.answer_verification import verify_answer

    question = "quote: subtotal 4,950, tax 891, what is the total?"
    wrong = verify_answer(question, "The total is 5,854.50.")
    assert wrong.corrected and not wrong.verified
    assert "5,841" in wrong.text
    right = verify_answer(question, "Total is 5,841.")
    assert right.verified and not right.corrected
    # Non-string / missing model answer must not crash the checker.
    missing = verify_answer("calculate 2 + 2", None)
    assert missing.corrected and "4" in missing.text
    untouched = verify_answer("write a poem", "roses are red")
    assert untouched.text == "roses are red" and not untouched.checked


def test_answer_budget_leak_removed_only_when_unstated():
    from friday.router.answer_verification import verify_answer

    leaked = verify_answer(
        "compare these phones for camera quality",
        "Within your 25,000 budget this one wins. Camera is great.")
    assert leaked.corrected and leaked.kind == "budget_leak"
    assert "25,000" not in leaked.text
    stated = verify_answer(
        "compare phones within a 25,000 budget",
        "Within your 25,000 budget this one wins.")
    assert not stated.corrected


def test_answer_split_subtasks_isolation():
    from friday.router.answer_verification import (
        isolated_prompt, split_subtasks)

    parts = split_subtasks(
        "Plan a trip with hotel and flight options for three "
        "days please. Also compare phones for shopping, which "
        "phone should I buy with a good charger?")
    assert len(parts) == 2
    assert {p.domain for p in parts} == {"travel", "shopping"}
    assert "ONLY the subtask" in isolated_prompt(parts[0])
    # Action instructions are never split away from their task.
    action = split_subtasks(
        "Remind me to book the hotel for the trip tomorrow "
        "morning and also send the phone comparison to me "
        "afterwards please, thanks a lot.")
    assert len(action) == 1
    assert len(split_subtasks("short")) == 1

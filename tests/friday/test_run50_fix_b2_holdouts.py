"""Run50 fix lane B (retry) holdouts: Windows handle/lock
lifetime, simulated on POSIX where the host allows it.

Run50 Windows failures, one lifetime root: handles kept
open past their use block deletion/replacement on Windows
(plain opens deny delete sharing; POSIX unlink-of-open
hid every one of these):

- run49_c interprocess_lock replaced/symlinked sidecar:
  the run49 fd cache kept the sidecar open between
  acquisitions, so unlink/recreate hit PermissionError.
- memory TestJSONFileStore teardown WinError 32 on
  .json.lock x7: same cached fd outliving the store.
- prod5_a second instance PermissionError and
  prod_stream_g router.db PermissionError: profile
  handles (cached sidecars, stores reached only via
  __slots__/dict keys/non-_conn attributes) surviving
  panel close / owner release.

Fixes pinned here: no fd cache on Windows (close on
exit), idle cached fds releasable via close_cached_locks
and released by PanelState.close, close-walk reaches
slots/dict-key stores, close_store closes a connection
under any attribute name.
"""
import os
import shutil
import sqlite3

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")


def _key(path):
    return os.path.normcase(os.path.abspath(str(path)))


# ------------------------------------------------ windows lock lifetime
def test_windows_lock_fd_not_cached_sidecar_replaceable(
        tmp_path, monkeypatch):
    from friday import atomic_io
    from friday.atomic_io import interprocess_lock

    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    target = tmp_path / "state.json"
    for _ in range(3):
        with interprocess_lock(target, timeout_s=2):
            pass
        # Nothing cached between acquisitions: the
        # sidecar is deletable/replaceable immediately,
        # which is the Windows teardown/replacement op.
        assert _key(target) not in atomic_io._IPC_FDS
    lock_path = tmp_path / "state.json.lock"
    lock_path.unlink()
    lock_path.write_bytes(b"\0")
    with interprocess_lock(target, timeout_s=2):
        pass
    # Symlinked sidecar still refused, cache or not.
    lock_path.unlink()
    elsewhere = tmp_path / "elsewhere.lock"
    elsewhere.write_bytes(b"\0")
    try:
        lock_path.symlink_to(elsewhere)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(OSError):
        with interprocess_lock(target, timeout_s=2):
            pass
    assert _key(target) not in atomic_io._IPC_FDS


def test_windows_json_store_teardown_deletes_lock(
        tmp_path, monkeypatch):
    # The TestJSONFileStore shape: store writes take the
    # interprocess lock; TemporaryDirectory teardown then
    # deletes the whole tree including .json.lock.
    from friday import atomic_io
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    from friday.memory.stores import JSONFileStore

    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    store = JSONFileStore(str(tmp_path / "test.json"))
    store.store(MemoryEntry(
        content="python is a language",
        tier=MemoryTier.SEMANTIC))
    assert (tmp_path / "test.json.lock").is_file()
    assert _key(tmp_path / "test.json") \
        not in atomic_io._IPC_FDS
    shutil.rmtree(tmp_path)
    assert not tmp_path.exists()


def test_close_cached_locks_idle_only_and_reacquire(
        tmp_path, monkeypatch):
    from friday import atomic_io
    from friday.atomic_io import interprocess_lock

    monkeypatch.setattr(atomic_io, "_WINDOWS", False)
    target = tmp_path / "state.json"
    with interprocess_lock(target, timeout_s=2):
        # Held locks are never touched by the release.
        # Scoped to this tree: a global release rightly
        # closes other tests' idle cached fds, so an exact
        # global count is order-dependent, not semantics.
        assert atomic_io.close_cached_locks(tmp_path) == 0
        os.fstat(atomic_io._IPC_FDS[_key(target)][1])
    assert _key(target) in atomic_io._IPC_FDS
    # Scoped release misses other trees, hits this one.
    assert atomic_io.close_cached_locks(
        tmp_path / "elsewhere") == 0
    assert atomic_io.close_cached_locks(tmp_path) == 1
    assert _key(target) not in atomic_io._IPC_FDS
    (tmp_path / "state.json.lock").unlink()
    # Next acquisition simply reopens/recreates.
    with interprocess_lock(target, timeout_s=2):
        pass
    assert (tmp_path / "state.json.lock").is_file()
    # Scoped cleanup: do not close other tests' idle fds.
    atomic_io.close_cached_locks(tmp_path)


# ------------------------------------------------ close-walk shapes
def test_close_store_any_attribute_and_slots(tmp_path):
    from friday.sqlite_guard import (
        StoreClosedError, close_store)

    class OddStore:
        __slots__ = ("_db",)

        def __init__(self, path):
            self._db = sqlite3.connect(str(path))

    class AliasedStore:
        def __init__(self, path):
            self.connection = sqlite3.connect(str(path))
            self._sqlite = self.connection

    odd = OddStore(tmp_path / "odd.db")
    aliased = AliasedStore(tmp_path / "aliased.db")
    assert close_store(odd) is True
    assert close_store(aliased) is True
    # Double close stays clean; every alias is the typed
    # closed stand-in, never a dead connection.
    assert close_store(odd) is True
    assert close_store(aliased) is True
    with pytest.raises(StoreClosedError):
        odd._db.execute("SELECT 1")
    with pytest.raises(StoreClosedError):
        aliased._sqlite.execute("SELECT 1")
    (tmp_path / "odd.db").unlink()
    (tmp_path / "aliased.db").unlink()


def test_panel_close_reaches_slots_and_dict_key_stores(
        tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.atomic_io import interprocess_lock
    from friday.router.quota import QuotaLedger
    from friday.sqlite_guard import StoreClosedError

    class SlotsComponent:
        __slots__ = ("ledger",)

        def __init__(self, ledger):
            self.ledger = ledger

    # A cached sidecar fd from panel-command work must
    # not survive panel close either.
    with interprocess_lock(
            tmp_path / "pending-conversation.json"):
        pass

    panel = PanelState.__new__(PanelState)
    panel.profile_dir = tmp_path
    panel.component = SlotsComponent(
        QuotaLedger(tmp_path / "slots"))
    key_store = QuotaLedger(tmp_path / "keyed")
    panel.by_store = {key_store: "quota"}
    panel.close()
    assert panel.close_errors == []
    for store in (panel.component.ledger, key_store):
        assert type(store._conn).__name__ \
            == "_ClosedConnection"
    # Closed handles release the files: unlink is the
    # Windows teardown op that hit PermissionError.
    (tmp_path / "slots" / "router.db").unlink()
    (tmp_path / "keyed" / "router.db").unlink()
    (tmp_path / "pending-conversation.json.lock").unlink()
    with pytest.raises(StoreClosedError):
        key_store._conn.execute("SELECT 1")
    panel.close()
    assert panel.close_errors == []


def test_second_ledger_same_db_after_owner_close(tmp_path):
    # Owner + degraded second instance share router.db;
    # once the owner closes, the file is replaceable
    # while the second instance's own handle is the only
    # one left, and closing it releases the file fully.
    from friday.router.quota import QuotaLedger

    owner = QuotaLedger(tmp_path)
    second = QuotaLedger(tmp_path)
    owner.close()
    second.close()
    (tmp_path / "router.db").unlink()
    assert not (tmp_path / "router.db").exists()
    # A fresh instance recreates cleanly on the same path.
    fresh = QuotaLedger(tmp_path)
    fresh.close()
    (tmp_path / "router.db").unlink()

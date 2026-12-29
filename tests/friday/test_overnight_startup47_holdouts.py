"""startup47 holdouts: batched store init in open_resilient.

Fresh-profile PanelState setup was fsync-bound (every CREATE
TABLE/INDEX autocommitted; executescript implicitly commits, so
stores could not batch).  open_resilient now runs each store's
init inside one transaction.  These tests pin the durability
contract that must not move: synchronous stays FULL unless the
store itself chose otherwise, WAL/secure_delete pragmas really
apply, a crash/exception mid-init leaves no partial schema, and
the returned connection keeps legacy isolation semantics.
"""
import sqlite3

import pytest

from friday.sqlite_guard import open_resilient


def _tables(path):
    conn = sqlite3.connect(str(path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def _schema_init(conn):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS a (id TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS b (id TEXT PRIMARY KEY, v TEXT);
        CREATE INDEX IF NOT EXISTS idx_a_v ON a(v);
        CREATE VIRTUAL TABLE IF NOT EXISTS a_fts USING fts5(v);
    """)
    conn.commit()


def test_fresh_init_one_transaction_full_sync_wal(tmp_path):
    traced = []

    def init(conn):
        conn.set_trace_callback(traced.append)
        _schema_init(conn)

    conn, quarantined, _ = open_resilient(tmp_path / "s.db", init)
    try:
        assert quarantined is None
        assert {"a", "b", "a_fts"} <= _tables(tmp_path / "s.db")
        # One BEGIN for the whole schema, not one per statement.
        begins = [s for s in traced
                   if s.strip().upper().startswith("BEGIN")]
        assert len(begins) == 1
        # Durability untouched: WAL applied, synchronous FULL.
        assert conn.execute(
            "PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute(
            "PRAGMA synchronous").fetchone()[0] == 2
        assert conn.isolation_level == ""
        assert not conn.in_transaction
    finally:
        conn.close()


def test_execute_ddl_also_batched_and_legacy_runtime(tmp_path):
    def init(conn):
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (id TEXT PRIMARY KEY, v TEXT)")
        conn.execute("CREATE INDEX idx_t_v ON t(v)")
        # No commit: open_resilient commits the init batch.
    conn, quarantined, _ = open_resilient(tmp_path / "s.db", init)
    try:
        assert quarantined is None
        assert "t" in _tables(tmp_path / "s.db")
        # Legacy runtime semantics: implicit BEGIN on DML,
        # explicit BEGIN IMMEDIATE (providers/quota pattern).
        conn.execute("INSERT INTO t VALUES ('1', 'x')")
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO t VALUES ('2', 'y')")
        conn.commit()
        assert conn.execute(
            "SELECT count(*) FROM t").fetchone()[0] == 2
    finally:
        conn.close()


def test_warm_reopen_preserves_data(tmp_path):
    conn, _, _ = open_resilient(tmp_path / "s.db", _schema_init)
    conn.execute("INSERT INTO a VALUES ('1', 'keep')")
    conn.commit()
    conn.close()
    conn, quarantined, _ = open_resilient(
        tmp_path / "s.db", _schema_init)
    try:
        assert quarantined is None
        assert conn.execute(
            "SELECT v FROM a WHERE id='1'").fetchone()[0] == "keep"
    finally:
        conn.close()


def test_exception_mid_init_rolls_back_partial_schema(tmp_path):
    def init(conn):
        conn.executescript("""
            CREATE TABLE first_t (id TEXT);
            CREATE TABLE second_t (id TEXT);
        """)
        raise RuntimeError("simulated crash mid-init")

    with pytest.raises(RuntimeError):
        open_resilient(tmp_path / "s.db", init)
    # No half-migrated store: neither table persisted, and the
    # healthy file was not quarantined for a non-DB error.
    assert _tables(tmp_path / "s.db") == set()
    assert not list(tmp_path.glob("*.corrupt-*"))
    # Next boot re-runs the idempotent init cleanly.
    conn, quarantined, _ = open_resilient(
        tmp_path / "s.db", _schema_init)
    conn.close()
    assert quarantined is None


def test_failure_verdict_rolls_back(tmp_path):
    def init(conn):
        conn.execute("CREATE TABLE t (id TEXT)")
        return False

    conn, quarantined, _ = open_resilient(tmp_path / "s.db", init)
    conn.close()
    # Existing contract: failure verdict degrades honestly...
    assert quarantined == "unmovable"
    # ...and its partial schema did not persist.
    assert "t" not in _tables(tmp_path / "s.db")


def test_commit_mid_init_then_corrupt_error_quarantines_batch(
        tmp_path):
    calls = {"n": 0}

    def init(conn):
        calls["n"] += 1
        conn.execute("CREATE TABLE batch_one (id TEXT)")
        conn.commit()
        if calls["n"] == 1:
            conn.execute("CREATE TABLE batch_two (id TEXT)")
            raise sqlite3.DatabaseError(
                "database disk image is malformed")
        conn.execute("CREATE TABLE batch_two (id TEXT)")
        conn.commit()

    conn, quarantined, _ = open_resilient(tmp_path / "s.db", init)
    conn.close()
    assert quarantined not in (None, "unmovable")
    # The quarantined copy holds exactly the committed batch:
    # batch_two was still in the rolled-back transaction.
    assert _tables(quarantined) == {"batch_one"}
    assert _tables(tmp_path / "s.db") == {"batch_one", "batch_two"}


def test_script_split_trigger_and_semicolons_in_strings(tmp_path):
    def init(conn):
        conn.executescript("""
            CREATE TABLE t (id TEXT, v TEXT DEFAULT 'a;b');
            CREATE TABLE log (v TEXT);
            CREATE TRIGGER trg AFTER INSERT ON t BEGIN
                INSERT INTO log VALUES ('x;y');
                UPDATE log SET v = v || ';z';
            END;
            -- comment with ; semicolon
            CREATE TABLE after_t (id TEXT)
        """)
        conn.commit()

    conn, quarantined, _ = open_resilient(tmp_path / "s.db", init)
    try:
        assert quarantined is None
        conn.execute("INSERT INTO t (id) VALUES ('1')")
        conn.commit()
        assert conn.execute(
            "SELECT v FROM t").fetchone()[0] == "a;b"
        assert conn.execute(
            "SELECT v FROM log").fetchone()[0] == "x;y;z"
        assert "after_t" in _tables(tmp_path / "s.db")
    finally:
        conn.close()


def test_journal_mode_after_write_still_applies(tmp_path):
    # journal_mode is a silent no-op inside a transaction; the
    # proxy must commit first rather than quietly drop WAL.
    def init(conn):
        conn.execute("CREATE TABLE t (id TEXT)")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE u (id TEXT)")
        conn.commit()

    conn, _, _ = open_resilient(tmp_path / "s.db", init)
    try:
        assert conn.execute(
            "PRAGMA journal_mode").fetchone()[0] == "wal"
        assert {"t", "u"} <= _tables(tmp_path / "s.db")
    finally:
        conn.close()


def test_vacuum_and_executemany_in_init(tmp_path):
    def init(conn):
        conn.execute("CREATE TABLE t (id TEXT)")
        conn.executemany("INSERT INTO t VALUES (?)",
                         [("1",), ("2",)])
        conn.execute("VACUUM")
        conn.execute("CREATE TABLE u (id TEXT)")
        conn.commit()

    conn, quarantined, _ = open_resilient(tmp_path / "s.db", init)
    try:
        assert quarantined is None
        assert conn.execute(
            "SELECT count(*) FROM t").fetchone()[0] == 2
        assert "u" in _tables(tmp_path / "s.db")
    finally:
        conn.close()


def test_store_chosen_pragmas_preserved(tmp_path):
    # Quota ledger chose WAL+NORMAL for itself; memory import
    # keeps FULL + secure_delete.  Batching must not override
    # either store's durability choice.
    from friday.memory_import.store import MemoryImportStore
    from friday.router.quota import QuotaLedger

    quota = QuotaLedger(tmp_path)
    assert quota._conn.execute(
        "PRAGMA synchronous").fetchone()[0] == 1
    assert quota._conn.execute(
        "PRAGMA journal_mode").fetchone()[0] == "wal"
    quota._conn.close()

    store = MemoryImportStore(tmp_path)
    assert store._conn.execute(
        "PRAGMA synchronous").fetchone()[0] == 2
    assert store._conn.execute(
        "PRAGMA secure_delete").fetchone()[0] == 1
    assert {"import_batches", "source_messages",
            "tombstones"} <= _tables(tmp_path / "memory_import.db")
    store._conn.close()
    # Warm reopen of the real store still works.
    store = MemoryImportStore(tmp_path)
    store._conn.close()


def test_concurrent_fresh_init_same_file(tmp_path):
    import threading

    errors = []

    def worker(n):
        try:
            def init(conn):
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.executescript(
                    "CREATE TABLE IF NOT EXISTS t"
                    " (id TEXT PRIMARY KEY);"
                    "CREATE TABLE IF NOT EXISTS u (id TEXT);")
                conn.commit()

            conn, quarantined, _ = open_resilient(
                tmp_path / "c.db", init)
            assert quarantined is None
            conn.execute("INSERT OR IGNORE INTO t VALUES (?)",
                         (str(n),))
            conn.commit()
            conn.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,))
               for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    conn = sqlite3.connect(str(tmp_path / "c.db"))
    try:
        assert conn.execute(
            "SELECT count(*) FROM t").fetchone()[0] == 6
    finally:
        conn.close()


def test_legacy_partial_schema_migrates_in_one_batch(tmp_path):
    # Pre-migration shape: missing columns, NULL norm, wrong
    # FTS shape.  The whole migration is one init transaction;
    # rows must survive and the derived index must rebuild.
    from friday.brain.memory import ProfileMemory

    mem_dir = tmp_path / "memory"
    mem_dir.mkdir()
    conn = sqlite3.connect(str(mem_dir / "memory.db"))
    conn.executescript("""
        CREATE TABLE events (id TEXT PRIMARY KEY, text TEXT);
        INSERT INTO events VALUES ('e1', 'hello world');
        CREATE TABLE facts (id TEXT PRIMARY KEY, text TEXT);
        INSERT INTO facts VALUES ('f1', 'Sky is blue');
        CREATE TABLE preferences (key TEXT PRIMARY KEY);
        CREATE VIRTUAL TABLE memory_fts USING fts5(wrong);
    """)
    conn.commit()
    conn.close()

    memory = ProfileMemory(tmp_path)
    try:
        assert memory.quarantined is None
        assert memory._conn.execute(
            "SELECT norm FROM facts WHERE id='f1'"
        ).fetchone()[0]
        assert memory._conn.execute(
            "SELECT count(*) FROM memory_fts").fetchone()[0] >= 2
        assert memory._conn.execute(
            "PRAGMA synchronous").fetchone()[0] == 1  # ProfileMemory chose WAL NORMAL (speed audit)
    finally:
        memory.close()


def test_corrupt_file_still_quarantined(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(b"not a database at all" * 64)
    conn, quarantined, effective = open_resilient(path, _schema_init)
    try:
        assert quarantined not in (None, "unmovable")
        assert effective == path
        assert {"a", "b"} <= _tables(path)
    finally:
        conn.close()

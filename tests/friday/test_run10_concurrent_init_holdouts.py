"""run10 holdouts: concurrent fresh init must not degrade.

Windows run10's sole failure was concurrent fresh init of one
file returning quarantined="unmovable" (recovered sibling) over
a healthy DB: journal_mode=WAL ran before busy_timeout was set,
and deferred BEGIN let every opener read an empty schema before
one died on the write-lock upgrade.  open_resilient now presets
busy_timeout, init writes BEGIN IMMEDIATE, and a locked first
open retries the real path instead of degrading.
"""
import sqlite3

from friday.sqlite_guard import open_resilient


def test_locked_first_open_retries_real_path(tmp_path):
    calls = {"n": 0, "busy": None}

    def init(conn):
        calls["n"] += 1
        calls["busy"] = conn.execute(
            "PRAGMA busy_timeout").fetchone()[0]
        if calls["n"] < 3:
            raise sqlite3.OperationalError("database is locked")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS t (id TEXT PRIMARY KEY)")

    conn, quarantined, effective = open_resilient(
        tmp_path / "c.db", init)
    try:
        assert quarantined is None
        assert effective == tmp_path / "c.db"
        assert calls["n"] == 3
        assert calls["busy"] >= 30000
        assert not list(tmp_path.glob("*.recovered-*.db"))
    finally:
        conn.close()


def test_concurrent_fresh_init_many_threads(tmp_path):
    import threading

    errors = []
    barrier = threading.Barrier(12)

    def worker(n):
        try:
            barrier.wait(timeout=10)

            def init(conn):
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.executescript(
                    "CREATE TABLE IF NOT EXISTS t"
                    " (id TEXT PRIMARY KEY);"
                    "CREATE TABLE IF NOT EXISTS u (id TEXT);")
                conn.commit()

            conn, quarantined, effective = open_resilient(
                tmp_path / "c.db", init)
            assert quarantined is None
            assert effective == tmp_path / "c.db"
            conn.execute(
                "INSERT OR IGNORE INTO t VALUES (?)", (str(n),))
            conn.commit()
            conn.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,))
               for i in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    conn = sqlite3.connect(str(tmp_path / "c.db"))
    try:
        assert conn.execute(
            "SELECT count(*) FROM t").fetchone()[0] == 12
    finally:
        conn.close()

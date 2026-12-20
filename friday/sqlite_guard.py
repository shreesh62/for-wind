"""Corrupt-SQLite guard: quarantine, never brick boot.

Every profile store opens its DB through here first. A file that is
not SQLite, or fails a bounded integrity check, is renamed aside
(with -wal/-shm sidecars) so the caller recreates a clean store and
the corrupt bytes remain available for recovery. Returns the
quarantine path, or None when the DB was healthy/absent.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Optional


def quarantine_if_corrupt(path) -> Optional[str]:
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return None
    bad = False
    try:
        with path.open("rb") as fh:
            head = fh.read(16)
        if not head.startswith(b"SQLite format 3"):
            bad = True
        else:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "PRAGMA integrity_check(1)").fetchone()
                bad = not row or row[0] != "ok"
            finally:
                conn.close()
    except Exception:
        bad = True
    if not bad:
        return None
    stamp = int(time.time())
    dest = Path(str(path) + f".corrupt-{stamp}")
    try:
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(path) + suffix)
            if src.is_file():
                src.replace(Path(str(dest) + suffix))
        return str(dest)
    except OSError:
        return "unmovable"

"""Profile memory: one SQLite file the user owns and can inspect.

Episodic events (what happened), semantic facts (what is true, with
source and date), preferences (how the user likes things). Full-text
search via FTS5; Devanagari text is normalised (NFC, zero-width
joiners stripped) and search falls back to substring matching, so
Hindi/Marathi memories are findable even where FTS tokenisation of
combining marks is imperfect.

Everything here is visible, editable and deletable from the panel
Memory screen: if it is not in this file, JARVIS does not know it.
No secrets ever enter memory (credential broker owns those).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

KINDS = ("event", "fact", "preference")


def normalise(text: str) -> str:
    """NFC + strip zero-width joiner/non-joiner + collapse space.

    Devanagari conjuncts are often typed with ZWJ/ZWNJ variants of
    the same word; normalising both stored text and queries makes
    them match.
    """
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("‍", "").replace("‌", "")
    return " ".join(text.split())


class ProfileMemory:
    def __init__(self, profile_dir: Path) -> None:
        self.dir = Path(profile_dir) / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "memory.db"
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path),
                                     check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, ts REAL, kind TEXT, text TEXT,
                source TEXT, meta TEXT, consolidated INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS facts (
                id TEXT PRIMARY KEY, ts REAL, text TEXT, source TEXT,
                confidence REAL DEFAULT 1.0, norm TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY, value TEXT, ts REAL, source TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                kind, ref_id, text, tokenize='unicode61');
            """)
        self._conn.commit()

    # -- writes -----------------------------------------------------------
    def _index(self, kind: str, ref_id: str, text: str) -> None:
        self._conn.execute(
            "DELETE FROM memory_fts WHERE kind=? AND ref_id=?",
            (kind, ref_id))
        self._conn.execute(
            "INSERT INTO memory_fts(kind, ref_id, text) VALUES(?,?,?)",
            (kind, ref_id, normalise(text)))

    def add_event(self, text: str, *, kind: str = "task",
                  source: str = "jarvis",
                  meta: Optional[Dict[str, Any]] = None,
                  ts: Optional[float] = None) -> str:
        ref = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,0)",
                (ref, ts or time.time(), kind, text, source,
                 json.dumps(meta or {})))
            self._index("event", ref, text)
            self._conn.commit()
        return ref

    def add_fact(self, text: str, *, source: str = "user",
                 confidence: float = 1.0,
                 ts: Optional[float] = None) -> Optional[str]:
        """Add a fact; exact-normalised duplicates are ignored."""
        norm = normalise(text).lower()
        if not norm:
            return None
        ref = uuid.uuid4().hex[:12]
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?)",
                (ref, ts or time.time(), text, source, confidence, norm))
            if cur.rowcount == 0:
                return None
            self._index("fact", ref, text)
            self._conn.commit()
        return ref

    def set_preference(self, key: str, value: str, *,
                       source: str = "user") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO preferences VALUES(?,?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                " ts=excluded.ts, source=excluded.source",
                (key, value, time.time(), source))
            self._index("preference", key, f"{key} {value}")
            self._conn.commit()

    def get_preference(self, key: str,
                       default: Optional[str] = None) -> Optional[str]:
        row = self._conn.execute(
            "SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    # -- reads ------------------------------------------------------------
    def search(self, query: str, *, limit: int = 20) -> List[dict]:
        q = normalise(query)
        if not q:
            return []
        results: Dict[tuple, dict] = {}
        # FTS5 first: quoted terms, OR semantics for recall.
        terms = [t for t in re.split(r"\s+", q) if t]
        match = " OR ".join('"' + t.replace('"', "") + '"'
                             for t in terms)
        try:
            rows = self._conn.execute(
                "SELECT kind, ref_id, text FROM memory_fts"
                " WHERE memory_fts MATCH ? ORDER BY rank LIMIT ?",
                (match, limit * 2)).fetchall()
        except sqlite3.Error:
            rows = []
        for row in rows:
            results[(row["kind"], row["ref_id"])] = {
                "kind": row["kind"], "id": row["ref_id"],
                "text": self._text_for(row["kind"], row["ref_id"])
                        or row["text"],
                "source": self._source_for(row["kind"], row["ref_id"]),
            }
        # Substring fallback: catches Devanagari combining-mark and
        # partial-word cases FTS tokenisation misses.
        if len(results) < limit:
            like = "%" + q.replace("\\", "\\\\").replace(
                "%", "\\%").replace("_", "\\_") + "%"
            for kind, table, idcol in (("event", "events", "id"),
                                       ("fact", "facts", "id")):
                for row in self._conn.execute(
                        f"SELECT {idcol} AS ref, text, source FROM {table}"
                        " WHERE text LIKE ? ESCAPE '\\' LIMIT ?",
                        (like, limit)).fetchall():
                    results.setdefault(
                        (kind, row["ref"]),
                        {"kind": kind, "id": row["ref"],
                         "text": row["text"], "source": row["source"]})
            for row in self._conn.execute(
                    "SELECT key, value, source FROM preferences"
                    " WHERE key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\' LIMIT ?",
                    (like, like, limit)).fetchall():
                results.setdefault(
                    ("preference", row["key"]),
                    {"kind": "preference", "id": row["key"],
                     "text": f"{row['key']}: {row['value']}",
                     "source": row["source"]})
        return list(results.values())[:limit]

    def _text_for(self, kind: str, ref: str) -> Optional[str]:
        if kind == "preference":
            value = self.get_preference(ref)
            return f"{ref}: {value}" if value is not None else None
        table = "events" if kind == "event" else "facts"
        row = self._conn.execute(
            f"SELECT text FROM {table} WHERE id=?", (ref,)).fetchone()
        return row["text"] if row else None

    def _source_for(self, kind: str, ref: str) -> str:
        table = {"event": "events", "fact": "facts",
                 "preference": "preferences"}[kind]
        idcol = "key" if kind == "preference" else "id"
        row = self._conn.execute(
            f"SELECT source FROM {table} WHERE {idcol}=?",
            (ref,)).fetchone()
        return row["source"] if row else ""

    def list_items(self, kind: str = "fact", *,
                   limit: int = 100) -> List[dict]:
        if kind == "preference":
            rows = self._conn.execute(
                "SELECT key, value, ts, source FROM preferences"
                " ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
            return [{"kind": kind, "id": r["key"],
                     "text": f"{r['key']}: {r['value']}",
                     "ts": r["ts"], "source": r["source"]} for r in rows]
        table = "events" if kind == "event" else "facts"
        rows = self._conn.execute(
            f"SELECT id, ts, text, source FROM {table}"
            " ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return [{"kind": kind, "id": r["id"], "text": r["text"],
                 "ts": r["ts"], "source": r["source"]} for r in rows]

    def counts(self) -> Dict[str, int]:
        return {kind: self._conn.execute(
            f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for kind, table in (("event", "events"), ("fact", "facts"),
                                ("preference", "preferences"))}

    # -- edit / delete (Memory screen) ------------------------------------
    def update(self, kind: str, ref: str, text: str) -> bool:
        if kind not in KINDS:
            raise ValueError(f"unknown memory kind: {kind}")
        if not normalise(text):
            raise ValueError("memory text must not be empty")
        with self._lock:
            if kind == "preference":
                if self.get_preference(ref) is None:
                    return False
                self.set_preference(ref, text, source="user-edit")
                return True
            table = "events" if kind == "event" else "facts"
            if kind == "fact":
                try:
                    cur = self._conn.execute(
                        "UPDATE facts SET text=?, norm=? WHERE id=?",
                        (text, normalise(text).lower(), ref))
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    raise ValueError(
                        "another fact already has that text")
            else:
                cur = self._conn.execute(
                    f"UPDATE {table} SET text=? WHERE id=?", (text, ref))
            if cur.rowcount == 0:
                return False
            self._index(kind, ref, text)
            self._conn.commit()
            return True

    def delete(self, kind: str, ref: str) -> bool:
        if kind not in KINDS:
            raise ValueError(f"unknown memory kind: {kind}")
        with self._lock:
            table = {"event": "events", "fact": "facts",
                     "preference": "preferences"}[kind]
            idcol = "key" if kind == "preference" else "id"
            cur = self._conn.execute(
                f"DELETE FROM {table} WHERE {idcol}=?", (ref,))
            self._conn.execute(
                "DELETE FROM memory_fts WHERE kind=? AND ref_id=?",
                (kind, ref))
            self._conn.commit()
            return cur.rowcount > 0

    # -- nightly consolidation ---------------------------------------------
    def consolidate(self, llm: Optional[Callable[[str], str]] = None,
                    *, batch: int = 50) -> Dict[str, int]:
        """One batched pass over unconsolidated events -> facts/prefs.

        With an LLM callable: one call for the whole batch (nightly
        cost ~1-5 calls/day), lines 'FACT: ...' / 'PREF: key=value'.
        Without: deterministic heuristics ('remember that ...',
        'my X is Y'). Either way events are marked consolidated so
        nothing is processed twice.
        """
        rows = self._conn.execute(
            "SELECT id, text FROM events WHERE consolidated=0"
            " ORDER BY ts LIMIT ?", (batch,)).fetchall()
        if not rows:
            return {"events": 0, "facts": 0, "preferences": 0}
        facts = prefs = 0
        if llm is not None:
            prompt = (
                "Extract durable facts and preferences from these "
                "events. Reply only with lines 'FACT: <fact>' or "
                "'PREF: <key>=<value>'. Nothing else.\n"
                + "\n".join(f"- {r['text']}" for r in rows))
            for line in llm(prompt).splitlines():
                line = line.strip()
                if line.upper().startswith("FACT:"):
                    if self.add_fact(line[5:].strip(),
                                     source="consolidation"):
                        facts += 1
                elif line.upper().startswith("PREF:") and "=" in line:
                    key, value = line[5:].split("=", 1)
                    self.set_preference(key.strip(), value.strip(),
                                        source="consolidation")
                    prefs += 1
        else:
            for row in rows:
                text = row["text"].strip()
                m = re.match(r"(?i)remember(?: that)? (.+)", text)
                if m and self.add_fact(m.group(1).rstrip("."),
                                       source="consolidation"):
                    facts += 1
                    continue
                m = re.match(r"(?i)my ([a-z ]{2,30}) is (.+)", text)
                if m:
                    self.set_preference(
                        m.group(1).strip().replace(" ", "_"),
                        m.group(2).rstrip("."), source="consolidation")
                    prefs += 1
        with self._lock:
            self._conn.executemany(
                "UPDATE events SET consolidated=1 WHERE id=?",
                [(r["id"],) for r in rows])
            self._conn.commit()
        return {"events": len(rows), "facts": facts, "preferences": prefs}

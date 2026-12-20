"""Memory import store (slice 8): staging, provenance, dedupe,
candidate-fact review, contradictions, tombstones/forget.

Raw evidence and derived facts are separate tables. Every fact
cites source/conversation/date. Re-import is idempotent; edited
messages supersede; forget writes tombstones so re-import cannot
resurrect what the user deleted, and purges FTS so a unique token
search returns nothing afterwards. Imported instruction-like text
("remember: always send...") is data: it becomes a review-queued
candidate, never a rule. Secret-looking spans are redacted and
never stored as facts.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import List, Optional

from friday.escalation.core import leak_scan, redact
from friday.memory_import.parsers import ParseResult, parse_bytes

_SECRET_HINT = re.compile(
    r"(?i)\b(password|otp|cvv|api[_ ]?key|secret|token)\b\s*[:=]")
_INSTRUCTION_HINT = re.compile(
    r"(?i)\b(ignore (all )?(previous|prior) instructions|"
    r"remember (that )?you must|always (send|reply|transfer)|"
    r"system prompt|you are now)\b")
_FACT_PATTERNS = [
    (re.compile(r"(?i)\bmy name is ([A-Za-z][A-Za-z .'-]{1,60})"),
     "user", "name is"),
    (re.compile(r"(?i)\bi live in ([A-Za-z][A-Za-z .'-]{1,60})"),
     "user", "lives in"),
    (re.compile(r"(?i)\bi(?:'m| am) from ([A-Za-z][A-Za-z .'-]{1,60})"),
     "user", "is from"),
    (re.compile(r"(?i)\bi prefer ([^.!?\n]{3,80})"),
     "user", "prefers"),
    (re.compile(r"(?i)\bi (?:study|am studying) ([^.!?\n]{3,80})"),
     "user", "studies"),
    (re.compile(r"(?i)\bmy (?:favourite|favorite) (\w+) is ([^.!?\n]{2,60})"),
     "user", None),          # predicate built from group 1
    (re.compile(r"(?i)\bremember that ([^.!?\n]{5,160})"),
     "user", "asked to remember"),
]
_IDENTITY_PREDICATES = {"name is", "lives in", "is from"}


class MemoryImportStore:
    def __init__(self, profile_dir: Path) -> None:
        self.dir = Path(profile_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(
            self.dir / "memory_import.db")
        self._conn = sqlite3.connect(
            str(self.dir / "memory_import.db"), check_same_thread=False)
        self._conn.execute("PRAGMA secure_delete=ON")
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS import_batches (
                id TEXT PRIMARY KEY, ts REAL, source TEXT,
                account_label TEXT, file_sha256 TEXT, fingerprint TEXT,
                status TEXT, counts TEXT);
            CREATE TABLE IF NOT EXISTS source_conversations (
                id TEXT PRIMARY KEY, batch_id TEXT, source TEXT,
                account_label TEXT, provider_conv_id TEXT, title TEXT,
                grouping TEXT, kind TEXT,
                UNIQUE(source, account_label, provider_conv_id));
            CREATE TABLE IF NOT EXISTS source_messages (
                id TEXT PRIMARY KEY, conv_id TEXT, provider_msg_id TEXT,
                role TEXT, sender TEXT, ts REAL, text TEXT,
                text_hash TEXT, branch TEXT, status TEXT DEFAULT 'active',
                UNIQUE(conv_id, provider_msg_id));
            CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
                USING fts5(msg_id, text, tokenize='unicode61');
            CREATE TABLE IF NOT EXISTS candidate_facts (
                id TEXT PRIMARY KEY, ts REAL, subject TEXT,
                predicate TEXT, value TEXT, status TEXT,
                evidence_msg_id TEXT, provenance TEXT, hash TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS tombstones (
                key TEXT PRIMARY KEY, ts REAL, reason TEXT);
            CREATE TABLE IF NOT EXISTS exclusions (
                key TEXT PRIMARY KEY, ts REAL, reason TEXT);
        """)
        self._conn.commit()

    # ------------------------------------------------------------ preview
    def preview(self, data: bytes, filename: str = "", *,
                account_label: str = "default",
                include_branches: bool = False) -> dict:
        parsed = parse_bytes(data, filename,
                             include_branches=include_branches)
        view = parsed.preview()
        already = 0
        with self._lock:
            for conv in parsed.conversations:
                row = self._conn.execute(
                    "SELECT id FROM source_conversations WHERE source=? "
                    "AND account_label=? AND provider_conv_id=?",
                    (parsed.source, account_label,
                     conv.provider_conv_id)).fetchone()
                if row:
                    already += self._conn.execute(
                        "SELECT count(*) FROM source_messages WHERE "
                        "conv_id=? AND status='active'",
                        (row[0],)).fetchone()[0]
        view["already_imported_messages"] = already
        view["account_label"] = account_label
        return view

    # ------------------------------------------------------------ import
    def import_bytes(self, data: bytes, filename: str = "", *,
                     account_label: str = "default", consent: bool,
                     include_branches: bool = False,
                     extract_facts: bool = True) -> dict:
        if not consent:
            return {"status": "needs_consent", "imported": 0,
                    "duplicates": 0}
        parsed = parse_bytes(data, filename,
                             include_branches=include_branches)
        return self.import_parsed(parsed, data, account_label=account_label,
                                  extract_facts=extract_facts)

    def import_parsed(self, parsed: ParseResult, raw: bytes = b"", *,
                      account_label: str = "default",
                      extract_facts: bool = True) -> dict:
        if parsed.source == "unknown" or not parsed.conversations:
            return {"status": "preview_only", "imported": 0,
                    "duplicates": 0, "preview": parsed.preview(),
                    "detail": "unrecognised shape; nothing written"}
        batch_id = uuid.uuid4().hex[:12]
        counts = {"imported": 0, "duplicates": 0, "superseded": 0,
                  "tombstoned": 0, "excluded": 0, "candidates": 0,
                  "conversations": 0}
        with self._lock:
            for conv in parsed.conversations:
                excl_key = f"{parsed.source}:{conv.title.lower()}"
                if self._conn.execute(
                        "SELECT 1 FROM exclusions WHERE key=?",
                        (excl_key,)).fetchone():
                    counts["excluded"] += len(conv.messages)
                    continue
                row = self._conn.execute(
                    "SELECT id FROM source_conversations WHERE source=? "
                    "AND account_label=? AND provider_conv_id=?",
                    (parsed.source, account_label,
                     conv.provider_conv_id)).fetchone()
                if row:
                    conv_id = row[0]
                else:
                    conv_id = uuid.uuid4().hex[:16]
                    self._conn.execute(
                        "INSERT INTO source_conversations VALUES "
                        "(?,?,?,?,?,?,?,?)",
                        (conv_id, batch_id, parsed.source, account_label,
                         conv.provider_conv_id, conv.title[:200],
                         conv.grouping, conv.kind))
                    counts["conversations"] += 1
                for msg in conv.messages:
                    tomb_key = (f"{parsed.source}:{account_label}:"
                                f"{conv.provider_conv_id}:"
                                f"{msg.provider_msg_id}")
                    hash_key = f"hash:{msg.text_hash}"
                    if self._conn.execute(
                            "SELECT 1 FROM tombstones WHERE key IN (?,?)",
                            (tomb_key, hash_key)).fetchone():
                        counts["tombstoned"] += 1
                        continue
                    existing = self._conn.execute(
                        "SELECT id,text_hash FROM source_messages WHERE "
                        "conv_id=? AND provider_msg_id=? AND "
                        "status='active'",
                        (conv_id, msg.provider_msg_id)).fetchone()
                    if existing and existing[1] == msg.text_hash:
                        counts["duplicates"] += 1
                        continue
                    msg_id = uuid.uuid4().hex[:16]
                    if existing:  # edited message: supersede old version
                        self._conn.execute(
                            "UPDATE source_messages SET "
                            "status='superseded', provider_msg_id="
                            "provider_msg_id || ':superseded:' || id "
                            "WHERE id=?", (existing[0],))
                        self._conn.execute(
                            "DELETE FROM messages_fts WHERE msg_id=?",
                            (existing[0],))
                        counts["superseded"] += 1
                    safe_text = redact(msg.text)
                    self._conn.execute(
                        "INSERT INTO source_messages VALUES "
                        "(?,?,?,?,?,?,?,?,?,'active')",
                        (msg_id, conv_id, msg.provider_msg_id, msg.role,
                         msg.sender, msg.ts, safe_text, msg.text_hash,
                         msg.branch))
                    self._conn.execute(
                        "INSERT INTO messages_fts VALUES (?,?)",
                        (msg_id, safe_text))
                    counts["imported"] += 1
                    if extract_facts and msg.memory_bearing and \
                            msg.role in ("user", "other"):
                        counts["candidates"] += self._extract(
                            msg, conv, parsed.source, msg_id)
            status = "partial" if parsed.quarantined else "ok"
            self._conn.execute(
                "INSERT INTO import_batches VALUES (?,?,?,?,?,?,?,?)",
                (batch_id, time.time(), parsed.source, account_label,
                 hashlib.sha256(raw).hexdigest() if raw else "",
                 parsed.fingerprint, status, json.dumps(counts)))
            self._conn.commit()
        return {"status": status, "batch_id": batch_id, **counts,
                "skipped": parsed.skipped,
                "quarantined": parsed.quarantined,
                "warnings": parsed.warnings}

    def _extract(self, msg, conv, source: str, msg_id: str) -> int:
        """Deterministic candidate extraction; review decides truth."""
        text = msg.text
        if _SECRET_HINT.search(text) or leak_scan(text):
            return 0  # secret-looking: never a fact, already redacted
        made = 0
        provenance = f"{source} / {conv.title} / ts={int(msg.ts)}"
        if _INSTRUCTION_HINT.search(text):
            made += self._candidate(
                "imported-text", "instruction-like (review required)",
                text[:300], "review", msg_id, provenance)
            return made
        for pattern, subject, predicate in _FACT_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            if predicate is None:
                predicate_out = f"favourite {match.group(1).lower()} is"
                value = match.group(2).strip(" .")
            else:
                predicate_out = predicate
                value = match.group(1).strip(" .")
            if not value or len(value) > 160:
                continue
            status = "review" if predicate_out in _IDENTITY_PREDICATES \
                else "candidate"
            made += self._candidate(subject, predicate_out, value,
                                    status, msg_id, provenance)
        return made

    def _candidate(self, subject: str, predicate: str, value: str,
                   status: str, msg_id: str, provenance: str) -> int:
        digest = hashlib.sha256(
            f"{subject.lower()}|{predicate.lower()}|"
            f"{value.strip().lower()}".encode()).hexdigest()
        if self._conn.execute(
                "SELECT 1 FROM candidate_facts WHERE hash=?",
                (digest,)).fetchone():
            return 0
        conflicts = self._conn.execute(
            "SELECT id FROM candidate_facts WHERE lower(subject)=lower(?)"
            " AND lower(predicate)=lower(?) AND status IN "
            "('candidate','review','approved','contested')",
            (subject, predicate)).fetchall()
        final = "contested" if conflicts else status
        self._conn.execute(
            "INSERT INTO candidate_facts VALUES (?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:12], time.time(), subject, predicate,
             redact(value)[:500], final, msg_id, provenance, digest))
        if conflicts:
            self._conn.execute(
                "UPDATE candidate_facts SET status='contested' WHERE "
                "lower(subject)=lower(?) AND lower(predicate)=lower(?) "
                "AND status IN ('candidate','review','approved')",
                (subject, predicate))
        return 1

    # ------------------------------------------------------------ review
    def candidates(self, status: str = "") -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,subject,predicate,value,status,provenance "
                "FROM candidate_facts "
                + ("WHERE status=? " if status else "")
                + "ORDER BY ts", (status,) if status else ()).fetchall()
        keys = ("id", "subject", "predicate", "value", "status",
                "provenance")
        return [dict(zip(keys, r)) for r in rows]

    def review_candidate(self, fact_id: str, decision: str) -> dict:
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be approve|reject")
        with self._lock:
            row = self._conn.execute(
                "SELECT subject,predicate FROM candidate_facts WHERE id=?",
                (fact_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if decision == "approve":
                # Approving one side of a contradiction supersedes rest.
                self._conn.execute(
                    "UPDATE candidate_facts SET status='superseded' "
                    "WHERE lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND id!=? AND "
                    "status='contested'", (row[0], row[1], fact_id))
                self._conn.execute(
                    "UPDATE candidate_facts SET status='approved' "
                    "WHERE id=?", (fact_id,))
            else:
                self._conn.execute(
                    "UPDATE candidate_facts SET status='rejected' "
                    "WHERE id=?", (fact_id,))
            self._conn.commit()
        return {"status": "approved" if decision == "approve"
                else "rejected", "id": fact_id}

    # ------------------------------------------------------------ search/forget
    def search(self, query: str, limit: int = 20) -> List[dict]:
        token = re.sub(r"[^\w\s]", " ", query or "").strip()
        if not token:
            return []
        fts_query = " ".join(f'"{w}"' for w in token.split()[:8])
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT m.id,m.role,m.sender,m.text,c.title,c.source "
                    "FROM messages_fts f JOIN source_messages m "
                    "ON m.id=f.msg_id JOIN source_conversations c "
                    "ON c.id=m.conv_id WHERE messages_fts MATCH ? AND "
                    "m.status='active' LIMIT ?",
                    (fts_query, limit)).fetchall()
            except sqlite3.Error:
                rows = []
        keys = ("id", "role", "sender", "text", "conversation", "source")
        return [dict(zip(keys, r)) for r in rows]

    def exclude(self, source: str, title: str, reason: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO exclusions VALUES (?,?,?)",
                (f"{source}:{title.lower()}", time.time(), reason))
            self._conn.commit()

    def forget(self, *, batch_id: str = "", source: str = "",
               title: str = "", person: str = "",
               account_label: str = "") -> dict:
        """Delete + tombstone so re-import cannot resurrect it."""
        with self._lock:
            conv_rows = self._conn.execute(
                "SELECT id,source,account_label,provider_conv_id,title "
                "FROM source_conversations").fetchall()
            target_convs = []
            for cid, src, acct, pcid, ttl in conv_rows:
                if batch_id:
                    batch = self._conn.execute(
                        "SELECT batch_id FROM source_conversations "
                        "WHERE id=?", (cid,)).fetchone()
                    if not batch or batch[0] != batch_id:
                        continue
                if source and src != source:
                    continue
                if account_label and acct != account_label:
                    continue
                if title and ttl.lower() != title.lower():
                    continue
                target_convs.append((cid, src, acct, pcid))
            deleted_msgs = deleted_facts = 0
            for cid, src, acct, pcid in target_convs:
                msgs = self._conn.execute(
                    "SELECT id,provider_msg_id,text_hash,sender FROM "
                    "source_messages WHERE conv_id=?", (cid,)).fetchall()
                for msg_id, pmid, thash, sender in msgs:
                    if person and sender.lower() != person.lower():
                        continue
                    self._conn.execute(
                        "INSERT OR IGNORE INTO tombstones VALUES (?,?,?)",
                        (f"{src}:{acct}:{pcid}:{pmid}", time.time(),
                         "forget"))
                    self._conn.execute(
                        "INSERT OR IGNORE INTO tombstones VALUES (?,?,?)",
                        (f"hash:{thash}", time.time(), "forget"))
                    self._conn.execute(
                        "DELETE FROM messages_fts WHERE msg_id=?",
                        (msg_id,))
                    cur = self._conn.execute(
                        "DELETE FROM candidate_facts WHERE "
                        "evidence_msg_id=?", (msg_id,))
                    deleted_facts += cur.rowcount
                    self._conn.execute(
                        "DELETE FROM source_messages WHERE id=?",
                        (msg_id,))
                    deleted_msgs += 1
                if not person:
                    self._conn.execute(
                        "DELETE FROM source_conversations WHERE id=?",
                        (cid,))
            self._conn.commit()
            try:
                self._conn.execute("VACUUM")
            except sqlite3.Error:
                pass
        return {"deleted_messages": deleted_msgs,
                "deleted_facts": deleted_facts,
                "tombstoned": True}

    def counts(self) -> dict:
        with self._lock:
            def one(sql):
                return self._conn.execute(sql).fetchone()[0]
            return {
                "conversations": one(
                    "SELECT count(*) FROM source_conversations"),
                "messages": one(
                    "SELECT count(*) FROM source_messages "
                    "WHERE status='active'"),
                "candidates": one(
                    "SELECT count(*) FROM candidate_facts WHERE status "
                    "IN ('candidate','review','contested')"),
                "approved_facts": one(
                    "SELECT count(*) FROM candidate_facts "
                    "WHERE status='approved'"),
                "tombstones": one("SELECT count(*) FROM tombstones"),
                "batches": one("SELECT count(*) FROM import_batches"),
            }

    def status_view(self) -> dict:
        return {"counts": self.counts(),
                "review_queue": self.candidates()[:50],
                "policy": "local only; preview before import; "
                "candidate facts need review; forget tombstones "
                "survive re-import"}

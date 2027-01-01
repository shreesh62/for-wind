"""Personal knowledge: people graph + told-whom ledger (slice 8).

Export-first by default: WhatsApp per-chat exports and Instagram
Messages JSON the user downloads themselves. Identity merges are
conservative (same display name is not same person; merge only on
user confirmation). A DM message means the speaker told that
person; a group message means they told the group. Answers
distinguish "X said Y" from "Y is true". Forget/exclude write
tombstones so re-import does not re-learn forgotten people.
"""
from __future__ import annotations

import hashlib
import math
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import List

from friday.memory.interfaces import redact_bounded as redact
from friday.memory_import.parsers import CanonicalConversation


def _safe_ts(value) -> float:
    """Finite non-bool timestamp, else 0.0 (huge ints overflow
    float()/isfinite and must not crash the import)."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return 0.0
    try:
        out = float(value)
    except OverflowError:
        return 0.0
    if not math.isfinite(out) or out < 0:
        return 0.0
    return min(out, time.time() + 300.0)


def _tombstone_key(kind: str, value: str) -> str:
    # A tombstone must not itself retain the forgotten name
    # in plaintext: store only its digest. Legacy plaintext
    # keys are still honoured on read (checked alongside).
    return kind + ":sha256:" + hashlib.sha256(
        value.lower().encode("utf-8", "replace")).hexdigest()


def _safe_field(value, cap: int = 500) -> str:
    # Redact before truncating identity/title fields: a
    # secret-shaped sender/title is stored nowhere raw.
    text = value if isinstance(value, str) else (
        str(value) if isinstance(value, (bool, int, float))
        else "")
    return redact(text[:200000])[:cap]


class PeopleKnowledge:
    def __init__(self, profile_dir: Path, self_name: str = "") -> None:
        self.dir = Path(profile_dir)
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(self.dir)
        self.self_name = self_name
        self._lock = threading.Lock()
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.execute("PRAGMA secure_delete=ON")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS people (
                    id TEXT PRIMARY KEY, display_name TEXT, is_self INTEGER);
                CREATE TABLE IF NOT EXISTS identities (
                    person_id TEXT, platform TEXT, handle TEXT,
                    confirmed INTEGER, UNIQUE(platform, handle));
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, platform TEXT, title TEXT,
                    kind TEXT, excluded INTEGER DEFAULT 0,
                    UNIQUE(platform, title));
                CREATE TABLE IF NOT EXISTS told_whom (
                    id TEXT PRIMARY KEY, ts REAL, speaker TEXT,
                    audience TEXT, platform TEXT, chat_title TEXT,
                    claim TEXT, direction TEXT, evidence_hash TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS people_tombstones (
                    key TEXT PRIMARY KEY, ts REAL, reason TEXT);
                CREATE TABLE IF NOT EXISTS merge_suggestions (
                    id TEXT PRIMARY KEY, person_a TEXT, person_b TEXT,
                    reason TEXT, status TEXT DEFAULT 'pending');
            """)
            conn.commit()
        self._conn, _q, _p = open_resilient(self.dir / "people_knowledge.db", _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q
        try:
            if str(_p) != ":memory:" and Path(_p).exists():
                os.chmod(_p, 0o600)
        except OSError:
            pass

    def _person(self, name: str, platform: str) -> str:
        handle = _safe_field(name.strip(), cap=200)
        platform = _safe_field(platform, cap=100)
        row = self._conn.execute(
            "SELECT person_id FROM identities WHERE platform=? AND "
            "lower(handle)=lower(?)", (platform, handle)).fetchone()
        if row:
            return row[0]
        # Same display name on another platform: suggest, never merge.
        other = self._conn.execute(
            "SELECT person_id FROM identities WHERE lower(handle)=lower(?)"
            " AND platform!=?", (handle, platform)).fetchone()
        person_id = uuid.uuid4().hex[:12]
        is_self = 1 if self.self_name and \
            handle.lower() == self.self_name.lower() else 0
        self._conn.execute("INSERT INTO people VALUES (?,?,?)",
                           (person_id, handle, is_self))
        self._conn.execute("INSERT INTO identities VALUES (?,?,?,?)",
                           (person_id, platform, handle, 0))
        if other:
            self._conn.execute(
                "INSERT INTO merge_suggestions VALUES (?,?,?,?, 'pending')",
                (uuid.uuid4().hex[:12], other[0], person_id,
                 f"same display name '{handle}' on two platforms"))
        return person_id

    def import_conversation(self, conv: CanonicalConversation,
                            platform: str, *,
                            consent: bool) -> dict:
        # Only a real True is consent ("false"/1 is not).
        if consent is not True:
            return {"status": "needs_consent", "imported": 0}
        counts = {"imported": 0, "duplicates": 0, "tombstoned": 0,
                  "excluded": 0}
        try:
            return self._import_locked(conv, platform, counts)
        except BaseException:
            with self._lock:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
            raise

    def _import_locked(self, conv, platform, counts) -> dict:
        platform = _safe_field(platform, cap=100)
        safe_title = _safe_field(conv.title, cap=200)
        with self._lock:
            chat_row = self._conn.execute(
                "SELECT id,excluded FROM chats WHERE platform=? AND "
                "lower(title)=lower(?)", (platform, safe_title)).fetchone()
            if chat_row and chat_row[1]:
                return {"status": "excluded", **counts,
                        "excluded": len(conv.messages)}
            if self._conn.execute(
                    "SELECT 1 FROM people_tombstones WHERE key IN (?,?)",
                    (f"chat:{platform}:{conv.title.lower()}",
                     f"chat::{conv.title.lower()}")).fetchone() or self._conn.execute(
                    "SELECT 1 FROM people_tombstones WHERE key IN (?,?)",
                    (_tombstone_key(
                        "chat", f"{platform}:{conv.title}"),
                     _tombstone_key(
                         "chat", f":{conv.title}"))).fetchone():
                return {"status": "tombstoned", **counts,
                        "tombstoned": len(conv.messages)}
            chat_id = chat_row[0] if chat_row else uuid.uuid4().hex[:12]
            if not chat_row:
                self._conn.execute(
                    "INSERT INTO chats VALUES (?,?,?,?,0)",
                    (chat_id, platform, safe_title, conv.kind))
            participants = sorted({m.sender for m in conv.messages
                                   if m.sender and m.sender.strip()})
            for name in participants:
                # A forgotten person must not be resurrected in
                # the people graph by re-importing the chat
                # their messages are tombstoned from.
                if self._conn.execute(
                        "SELECT 1 FROM people_tombstones WHERE key=?",
                        (f"person:{name.lower()}",)).fetchone() or self._conn.execute(
                        "SELECT 1 FROM people_tombstones WHERE key=?",
                        (_tombstone_key("person", name),)).fetchone():
                    continue
                self._person(name, platform)
            for msg in conv.messages:
                if not msg.sender or not msg.text:
                    continue
                if self._conn.execute(
                        "SELECT 1 FROM people_tombstones WHERE key=?",
                        (f"person:{msg.sender.lower()}",)).fetchone() or self._conn.execute(
                        "SELECT 1 FROM people_tombstones WHERE key=?",
                        (_tombstone_key("person", msg.sender),)).fetchone():
                    counts["tombstoned"] += 1
                    continue
                # An empty provider id is not an identity: hashing
                # it alone made every id-less message in a chat
                # overwrite the previous one as an "edit".
                msg_key = msg.provider_msg_id or hashlib.sha256(
                    f"{msg.sender}|{msg.ts}|{msg.text}".encode(
                        "utf-8", "replace")).hexdigest()
                # Conversation identity is part of evidence:
                # two same-title chats reusing a provider
                # message id are different evidence.
                evidence = hashlib.sha256(
                    f"{platform}|{conv.provider_conv_id}|"
                    f"{safe_title}|{msg_key}"
                    .encode()).hexdigest()
                if conv.kind == "group":
                    audience = f"group:{safe_title}"
                    direction = "group_heard"
                else:
                    others = [p for p in participants
                              if p != msg.sender]
                    if others:
                        audience = _safe_field(others[0], cap=200)
                    elif self.self_name and \
                            msg.sender.lower() != \
                            self.self_name.lower() and \
                            safe_title.lower() == \
                            msg.sender.lower():
                        # DM titled with the other person and
                        # only they spoke: the silent audience
                        # is self, not the speaker themselves.
                        audience = self.self_name
                    else:
                        audience = safe_title
                    if self._conn.execute(
                            "SELECT 1 FROM people_tombstones "
                            "WHERE key=?",
                            (f"person:{audience.lower()}",)
                    ).fetchone() or self._conn.execute(
                            "SELECT 1 FROM people_tombstones "
                            "WHERE key=?",
                            (_tombstone_key("person", audience),)
                    ).fetchone():
                        # A forgotten person must not be
                        # resurrected as the stored audience.
                        audience = "dm"
                    if self.self_name and \
                            msg.sender.lower() == self.self_name.lower():
                        direction = "self_told"
                    elif self.self_name and \
                            audience.lower() == self.self_name.lower():
                        direction = "told_self"
                    else:
                        direction = "third_party"
                safe_ts = _safe_ts(msg.ts)
                claim = redact(
                    msg.text,
                    keep_code_word_values=True)[:2000]
                safe_sender = _safe_field(msg.sender, cap=200)
                existing = self._conn.execute(
                    "SELECT claim,speaker,audience,direction "
                    "FROM told_whom WHERE "
                    "evidence_hash=?", (evidence,)).fetchone()
                if existing:
                    if existing[0] == claim and \
                            existing[1] == safe_sender and \
                            existing[2] == audience and \
                            existing[3] == direction:
                        counts["duplicates"] += 1
                    else:
                        # Edited message: old wording AND old
                        # attribution must not keep being
                        # recalled as current.
                        self._conn.execute(
                            "UPDATE told_whom SET claim=?, ts=?, "
                            "speaker=?, audience=?, platform=?, "
                            "chat_title=?, direction=? "
                            "WHERE evidence_hash=?",
                            (claim, safe_ts, safe_sender, audience,
                             platform, safe_title, direction,
                             evidence))
                        counts["imported"] += 1
                    continue
                self._conn.execute(
                    "INSERT INTO told_whom VALUES (?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:12], safe_ts, safe_sender,
                     audience, platform, safe_title,
                     claim, direction, evidence))
                counts["imported"] += 1
            self._conn.commit()
        return {"status": "ok", **counts}

    def told_whom(self, person: str = "", topic: str = "",
                  limit: int = 50) -> List[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) \
                or limit <= 0:
            return []
        limit = min(limit, 1000)
        if not isinstance(person, str) or \
                not isinstance(topic, str):
            return []
        clauses, params = [], []
        if person:
            clauses.append(
                "(lower(speaker)=lower(?) OR lower(audience)=lower(?))")
            params += [person, person]
        if topic:
            clauses.append("lower(claim) LIKE ? ESCAPE '\\'")
            params.append("%" + topic.lower().replace(
                "\\", "\\\\").replace("%", "\\%").replace(
                "_", "\\_") + "%")
        sql = ("SELECT ts,speaker,audience,platform,chat_title,claim,"
               "direction FROM told_whom "
               + (("WHERE " + " AND ".join(clauses) + " ")
                  if clauses else "")
               # Most recent first: a limit must keep the
               # relevant recent evidence, not the oldest.
               + "ORDER BY ts DESC LIMIT ?")
        with self._lock:
            rows = self._conn.execute(sql, (*params, limit)).fetchall()
        return [{"ts": ts, "speaker": speaker,
                 "audience": audience, "platform": platform,
                 "chat": title, "claim": claim,
                 "direction": direction,
                 "note": f"{speaker} said this; not verified true"}
                for ts, speaker, audience, platform, title, claim,
                direction in rows]

    def people(self) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT p.display_name, count(t.id), max(t.ts) FROM "
                "people p LEFT JOIN told_whom t ON t.speaker="
                "p.display_name GROUP BY p.id ORDER BY max(t.ts) DESC"
            ).fetchall()
            suggestions = self._conn.execute(
                "SELECT id,person_a,person_b,reason FROM "
                "merge_suggestions WHERE status='pending' "
                "LIMIT 501").fetchall()
        return {"people": [{"name": r[0], "messages": r[1],
                            "last_ts": r[2]} for r in rows[:1000]],
                "people_truncated": len(rows) > 1000,
                "merge_suggestions": [
                    {"id": s[0], "person_a": s[1], "person_b": s[2],
                     "reason": s[3]} for s in suggestions[:500]],
                "merge_suggestions_truncated":
                    len(suggestions) > 500}

    def confirm_merge(self, suggestion_id: str) -> bool:
        """Only the user merges identities across platforms."""
        with self._lock:
            row = self._conn.execute(
                "SELECT person_a,person_b FROM merge_suggestions WHERE "
                "id=? AND status='pending'", (suggestion_id,)).fetchone()
            if not row:
                return False
            keep, drop = row
            exists = {r[0] for r in self._conn.execute(
                "SELECT id FROM people WHERE id IN (?,?)",
                (keep, drop))}
            if keep not in exists or drop not in exists \
                    or keep == drop:
                # A suggestion pointing at a deleted person must
                # not move identities into the void.
                self._conn.execute(
                    "UPDATE merge_suggestions SET "
                    "status='stale' WHERE id=?", (suggestion_id,))
                self._conn.commit()
                return False
            self._conn.execute(
                "UPDATE identities SET person_id=?, confirmed=1 WHERE "
                "person_id=?", (keep, drop))
            self._conn.execute("DELETE FROM people WHERE id=?", (drop,))
            # Remap other pending suggestions off the deleted
            # person; drop self-referential leftovers.
            self._conn.execute(
                "UPDATE merge_suggestions SET person_a=? WHERE "
                "person_a=? AND status='pending'", (keep, drop))
            self._conn.execute(
                "UPDATE merge_suggestions SET person_b=? WHERE "
                "person_b=? AND status='pending'", (keep, drop))
            self._conn.execute(
                "DELETE FROM merge_suggestions WHERE "
                "person_a=person_b AND status='pending'")
            self._conn.execute(
                "UPDATE merge_suggestions SET status='confirmed' "
                "WHERE id=?", (suggestion_id,))
            self._conn.commit()
        return True

    def exclude_chat(self, platform: str, title: str) -> None:
        with self._lock:
            # Case-insensitive: excluding "chat" must exclude
            # the existing "Chat" row the import lookup finds,
            # not insert a second row it may never see.
            platform = _safe_field(platform, cap=100)
            title = _safe_field(title, cap=200)
            cur = self._conn.execute(
                "UPDATE chats SET excluded=1 WHERE platform=? "
                "AND lower(title)=lower(?)", (platform, title))
            if cur.rowcount == 0:
                self._conn.execute(
                    "INSERT INTO chats VALUES (?,?,?,?,1)",
                    (uuid.uuid4().hex[:12], platform, title, "dm"))
            self._conn.commit()

    def forget(self, *, person: str = "", platform: str = "",
               chat_title: str = "") -> dict:
        if not person and not platform and not chat_title:
            # Nothing specified is not "forgot everything":
            # claiming tombstoned success would be fabricated.
            return {"deleted": 0, "tombstoned": False,
                    "vacuum_error": "", "erasure_complete": False}
        with self._lock:
            deleted = 0
            safe_person = _safe_field(person, cap=200) if person else ""
            safe_chat = _safe_field(chat_title, cap=200) \
                if chat_title else ""
            safe_platform = _safe_field(platform, cap=100) \
                if platform else ""
            if person:
                cur = self._conn.execute(
                    "DELETE FROM told_whom WHERE "
                    "lower(speaker) IN (lower(?),lower(?)) "
                    "OR lower(audience) IN (lower(?),lower(?))",
                    (person, safe_person, person, safe_person))
                deleted += cur.rowcount
                self._conn.execute(
                    "DELETE FROM people_tombstones WHERE key=?",
                    (f"person:{person.lower()}",))
                self._conn.execute(
                    "INSERT OR IGNORE INTO people_tombstones VALUES "
                    "(?,?,?)", (_tombstone_key("person", person),
                                time.time(), "forget"))
                self._conn.execute(
                    "DELETE FROM identities WHERE "
                    "lower(handle) IN (lower(?),lower(?))",
                    (person, safe_person))
                self._conn.execute(
                    "DELETE FROM people WHERE "
                    "lower(display_name) IN (lower(?),lower(?))",
                    (person, safe_person))
                # Merge suggestions carry the name in their
                # reason text; forgetting must not leave it.
                escaped = person.lower().replace(
                    "\\", "\\\\").replace(
                    "%", "\\%").replace("_", "\\_")
                self._conn.execute(
                    "DELETE FROM merge_suggestions WHERE "
                    "lower(reason) LIKE ? ESCAPE '\\'",
                    (f"%{escaped}%",))
            if chat_title:
                # Scope to the named platform: forgetting the
                # WhatsApp "Team" chat must not erase the
                # Instagram chat with the same title.
                if platform:
                    cur = self._conn.execute(
                        "DELETE FROM told_whom WHERE platform IN (?,?) "
                        "AND lower(chat_title) IN "
                        "(lower(?),lower(?))",
                        (platform, safe_platform, chat_title,
                         safe_chat))
                else:
                    cur = self._conn.execute(
                        "DELETE FROM told_whom WHERE "
                        "lower(chat_title) IN (lower(?),lower(?))",
                        (chat_title, safe_chat))
                deleted += cur.rowcount
                self._conn.execute(
                    "INSERT OR IGNORE INTO people_tombstones VALUES "
                    "(?,?,?)",
                    (_tombstone_key(
                        "chat", f"{platform}:{chat_title}"),
                     time.time(), "forget"))
                if platform:
                    self._conn.execute(
                        "DELETE FROM chats WHERE platform IN (?,?) "
                        "AND lower(title) IN (lower(?),lower(?))",
                        (platform, safe_platform, chat_title,
                         safe_chat))
                else:
                    self._conn.execute(
                        "DELETE FROM chats WHERE lower(title) IN "
                        "(lower(?),lower(?))",
                        (chat_title, safe_chat))
            if platform and not chat_title:
                # Person+platform means both scopes; previously
                # the platform half was silently dropped while
                # tombstoned=True claimed the whole request.
                cur = self._conn.execute(
                    "DELETE FROM told_whom WHERE platform IN (?,?)",
                    (platform, safe_platform))
                deleted += cur.rowcount
                # Tombstone the known chats so re-importing the
                # same export cannot resurrect the platform's
                # data the user just forgot.
                for (title,) in self._conn.execute(
                        "SELECT title FROM chats WHERE "
                        "platform IN (?,?)",
                        (platform, safe_platform)).fetchall():
                    self._conn.execute(
                        "INSERT OR IGNORE INTO people_tombstones "
                        "VALUES (?,?,?)",
                        (_tombstone_key(
                            "chat", f"{platform}:{title or ''}"),
                         time.time(), "forget"))
                self._conn.execute(
                    "DELETE FROM chats WHERE platform IN (?,?)",
                    (platform, safe_platform))
            self._conn.commit()
            vacuum_error = ""
            try:
                self._conn.execute("VACUUM")
            except sqlite3.Error as exc:
                # Rows are deleted but plaintext may remain
                # in freelist pages: erasure is incomplete.
                vacuum_error = type(exc).__name__
        return {"deleted": deleted, "tombstoned": True,
                "vacuum_error": vacuum_error,
                "erasure_complete": not vacuum_error}

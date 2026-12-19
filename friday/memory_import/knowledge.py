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
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import List, Optional

from friday.escalation.core import redact
from friday.memory_import.parsers import CanonicalConversation


class PeopleKnowledge:
    def __init__(self, profile_dir: Path, self_name: str = "") -> None:
        self.dir = Path(profile_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.self_name = self_name
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            str(self.dir / "people_knowledge.db"),
            check_same_thread=False)
        self._conn.execute("PRAGMA secure_delete=ON")
        self._conn.executescript("""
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
        self._conn.commit()

    def _person(self, name: str, platform: str) -> str:
        handle = name.strip()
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
        if not consent:
            return {"status": "needs_consent", "imported": 0}
        counts = {"imported": 0, "duplicates": 0, "tombstoned": 0,
                  "excluded": 0}
        with self._lock:
            chat_row = self._conn.execute(
                "SELECT id,excluded FROM chats WHERE platform=? AND "
                "lower(title)=lower(?)", (platform, conv.title)).fetchone()
            if chat_row and chat_row[1]:
                return {"status": "excluded", **counts,
                        "excluded": len(conv.messages)}
            if self._conn.execute(
                    "SELECT 1 FROM people_tombstones WHERE key=?",
                    (f"chat:{platform}:{conv.title.lower()}",)).fetchone():
                return {"status": "tombstoned", **counts,
                        "tombstoned": len(conv.messages)}
            chat_id = chat_row[0] if chat_row else uuid.uuid4().hex[:12]
            if not chat_row:
                self._conn.execute(
                    "INSERT INTO chats VALUES (?,?,?,?,0)",
                    (chat_id, platform, conv.title, conv.kind))
            participants = sorted({m.sender for m in conv.messages
                                   if m.sender})
            for name in participants:
                self._person(name, platform)
            for msg in conv.messages:
                if not msg.sender or not msg.text:
                    continue
                if self._conn.execute(
                        "SELECT 1 FROM people_tombstones WHERE key=?",
                        (f"person:{msg.sender.lower()}",)).fetchone():
                    counts["tombstoned"] += 1
                    continue
                evidence = hashlib.sha256(
                    f"{platform}|{conv.title}|{msg.provider_msg_id}"
                    .encode()).hexdigest()
                if conv.kind == "group":
                    audience = f"group:{conv.title}"
                    direction = "group_heard"
                else:
                    others = [p for p in participants
                              if p != msg.sender]
                    audience = others[0] if others else conv.title
                    if self.self_name and \
                            msg.sender.lower() == self.self_name.lower():
                        direction = "self_told"
                    elif self.self_name and \
                            audience.lower() == self.self_name.lower():
                        direction = "told_self"
                    else:
                        direction = "third_party"
                try:
                    self._conn.execute(
                        "INSERT INTO told_whom VALUES (?,?,?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex[:12], msg.ts, msg.sender,
                         audience, platform, conv.title,
                         redact(msg.text)[:2000], direction, evidence))
                    counts["imported"] += 1
                except sqlite3.IntegrityError:
                    counts["duplicates"] += 1
            self._conn.commit()
        return {"status": "ok", **counts}

    def told_whom(self, person: str = "", topic: str = "",
                  limit: int = 50) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts,speaker,audience,platform,chat_title,claim,"
                "direction FROM told_whom ORDER BY ts").fetchall()
        out = []
        for ts, speaker, audience, platform, title, claim, direction \
                in rows:
            if person and person.lower() not in (
                    speaker.lower(), audience.lower()):
                continue
            if topic and topic.lower() not in claim.lower():
                continue
            out.append({"ts": ts, "speaker": speaker,
                        "audience": audience, "platform": platform,
                        "chat": title, "claim": claim,
                        "direction": direction,
                        "note": f"{speaker} said this; not verified true"})
            if len(out) >= limit:
                break
        return out

    def people(self) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT p.display_name, count(t.id), max(t.ts) FROM "
                "people p LEFT JOIN told_whom t ON t.speaker="
                "p.display_name GROUP BY p.id ORDER BY max(t.ts) DESC"
            ).fetchall()
            suggestions = self._conn.execute(
                "SELECT id,person_a,person_b,reason FROM "
                "merge_suggestions WHERE status='pending'").fetchall()
        return {"people": [{"name": r[0], "messages": r[1],
                            "last_ts": r[2]} for r in rows],
                "merge_suggestions": [
                    {"id": s[0], "person_a": s[1], "person_b": s[2],
                     "reason": s[3]} for s in suggestions]}

    def confirm_merge(self, suggestion_id: str) -> bool:
        """Only the user merges identities across platforms."""
        with self._lock:
            row = self._conn.execute(
                "SELECT person_a,person_b FROM merge_suggestions WHERE "
                "id=? AND status='pending'", (suggestion_id,)).fetchone()
            if not row:
                return False
            keep, drop = row
            self._conn.execute(
                "UPDATE identities SET person_id=?, confirmed=1 WHERE "
                "person_id=?", (keep, drop))
            self._conn.execute("DELETE FROM people WHERE id=?", (drop,))
            self._conn.execute(
                "UPDATE merge_suggestions SET status='confirmed' "
                "WHERE id=?", (suggestion_id,))
            self._conn.commit()
        return True

    def exclude_chat(self, platform: str, title: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO chats VALUES (?,?,?,?,1) ON CONFLICT"
                "(platform,title) DO UPDATE SET excluded=1",
                (uuid.uuid4().hex[:12], platform, title, "dm"))
            self._conn.commit()

    def forget(self, *, person: str = "", platform: str = "",
               chat_title: str = "") -> dict:
        with self._lock:
            deleted = 0
            if person:
                cur = self._conn.execute(
                    "DELETE FROM told_whom WHERE lower(speaker)=lower(?) "
                    "OR lower(audience)=lower(?)", (person, person))
                deleted += cur.rowcount
                self._conn.execute(
                    "INSERT OR IGNORE INTO people_tombstones VALUES "
                    "(?,?,?)", (f"person:{person.lower()}", time.time(),
                                "forget"))
                self._conn.execute(
                    "DELETE FROM identities WHERE lower(handle)=lower(?)",
                    (person,))
                self._conn.execute(
                    "DELETE FROM people WHERE lower(display_name)="
                    "lower(?)", (person,))
            if chat_title:
                cur = self._conn.execute(
                    "DELETE FROM told_whom WHERE lower(chat_title)="
                    "lower(?)", (chat_title,))
                deleted += cur.rowcount
                self._conn.execute(
                    "INSERT OR IGNORE INTO people_tombstones VALUES "
                    "(?,?,?)",
                    (f"chat:{platform}:{chat_title.lower()}", time.time(),
                     "forget"))
                self._conn.execute(
                    "DELETE FROM chats WHERE lower(title)=lower(?)",
                    (chat_title,))
            if platform and not chat_title and not person:
                cur = self._conn.execute(
                    "DELETE FROM told_whom WHERE platform=?", (platform,))
                deleted += cur.rowcount
            self._conn.commit()
            try:
                self._conn.execute("VACUUM")
            except sqlite3.Error:
                pass
        return {"deleted": deleted, "tombstoned": True}

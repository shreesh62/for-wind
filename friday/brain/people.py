"""Personal knowledge / people graph interface (seed for slice 9).

Requirement: know friends, who was told what, from WhatsApp /
Instagram DMs read frequently like a human in Chrome/apps under
the broad Messaging toggle. No connectors, no unofficial
libraries (ban risk), local only: records live in the profile,
never leave the machine, visible/editable/deletable in Memory UI,
and learning is off until the user turns it on.

Slice 7 ships the store + contract; the frequent GUI reading
routines (WhatsApp Web / Instagram in real Chrome, slice 3
operator + routines) and panel people view land in slice 9.
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

APPS = ("whatsapp", "instagram", "messenger", "telegram", "other")
DIRECTIONS = ("told_them", "they_told_me", "unknown")
_DIRECTION_ALIASES = {"outgoing": "told_them", "sent": "told_them",
                      "incoming": "they_told_me",
                      "received": "they_told_me",
                      "told": "told_them", "heard": "they_told_me"}


def normalize_person(name: str) -> str:
    """Case/space-insensitive identity; display name preserved."""
    return " ".join((name or "").strip().lower().split())


def normalize_direction(direction: str) -> str:
    d = (direction or "unknown").strip().lower()
    return _DIRECTION_ALIASES.get(d, d if d in DIRECTIONS
                                  else "unknown")


@dataclass
class Interaction:
    person: str
    app: str
    summary: str
    direction: str = "unknown"    # told_them | they_told_me | unknown
    ts: float = 0.0
    source: str = "gui_read"      # how JARVIS saw it, always honest

    def to_dict(self) -> dict:
        return {"person": self.person, "app": self.app,
                "summary": self.summary, "direction": self.direction,
                "ts": self.ts, "source": self.source}


class PeopleGraph:
    def __init__(self, profile_dir: Path) -> None:
        self.dir = Path(profile_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(
            self.dir / "people.db")
        self._conn = sqlite3.connect(
            str(self.dir / "people.db"), check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS interactions ("
            "id TEXT PRIMARY KEY, person TEXT, app TEXT, "
            "summary TEXT, direction TEXT, ts REAL, source TEXT)")
        self._conn.commit()

    def record(self, interaction: Interaction, *,
               messaging_enabled: bool,
               learning_enabled: bool) -> Optional[str]:
        """Governance: broad Messaging toggle + explicit learning
        consent, both required. Returns id or None if refused."""
        if not messaging_enabled or not learning_enabled:
            return None
        if interaction.app not in APPS or not interaction.person \
                or not interaction.summary:
            return None
        from friday.secrets_text import contains_secret
        if contains_secret(interaction.summary):
            return None  # secret-bearing summaries never stored
        person_key = normalize_person(interaction.person)
        direction = normalize_direction(interaction.direction)
        ts = interaction.ts or time.time()
        with self._lock:
            # Dedupe: same person/app/summary/direction same day.
            existing = self._conn.execute(
                "SELECT id FROM interactions WHERE "
                "lower(person)=? AND app=? AND summary=? AND "
                "direction=? AND abs(ts-?)<86400",
                (person_key, interaction.app,
                 interaction.summary[:2000], direction, ts)
            ).fetchone()
            if existing:
                return existing[0]
            ref = uuid.uuid4().hex[:12]
            self._conn.execute(
                "INSERT INTO interactions VALUES (?,?,?,?,?,?,?)",
                (ref, " ".join(interaction.person.split())[:120],
                 interaction.app, interaction.summary[:2000],
                 direction, ts, interaction.source))
            self._conn.commit()
        return ref

    def for_person(self, person: str) -> List[Interaction]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT person,app,summary,direction,ts,source "
                "FROM interactions WHERE lower(person)=? "
                "ORDER BY ts",
                (normalize_person(person),)).fetchall()
        return [Interaction(*r) for r in rows]

    def people(self) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT min(person), count(*), max(ts) FROM "
                "interactions GROUP BY lower(person) "
                "ORDER BY max(ts) DESC").fetchall()
        return [{"person": r[0], "interactions": r[1],
                 "last_ts": r[2]} for r in rows]

    def forget_person(self, person: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM interactions WHERE lower(person)=?",
                (normalize_person(person),))
            self._conn.commit()
            return cur.rowcount

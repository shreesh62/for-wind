"""Multi-agent where it measurably helps, one JARVIS on the surface.

Roles: planner (decompose), executor (GUI, serialised -- one pair
of hands on one laptop), verifier (evidence check), memory curator
(record what happened). Research fans out in parallel because
reading is parallel-safe; GUI actions never do, because two agents
fighting over one cursor is how tasks break.

Every stage checkpoints to SQLite in the profile folder, so a
crash, reboot or laptop sleep mid-task resumes from the last
completed stage instead of starting over or pretending.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

STAGES = ("plan", "execute", "verify", "curate")


class CheckpointStore:
    def __init__(self, profile_dir: Path) -> None:
        self.path = Path(profile_dir) / "brain.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path),
                                     check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS agent_tasks ("
            " id TEXT PRIMARY KEY, goal TEXT, status TEXT, stage TEXT,"
            " state TEXT, created_at REAL, updated_at REAL)")
        self._conn.commit()

    def create(self, goal: str) -> str:
        ref = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_tasks VALUES(?,?,?,?,?,?,?)",
                (ref, goal, "running", "", "{}", now, now))
            self._conn.commit()
        return ref

    def checkpoint(self, ref: str, stage: str, state: Dict[str, Any],
                   status: str = "running") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE agent_tasks SET stage=?, state=?, status=?,"
                " updated_at=? WHERE id=?",
                (stage, json.dumps(state, default=str), status,
                 time.time(), ref))
            self._conn.commit()

    def get(self, ref: str) -> Optional[dict]:
        row = self._conn.execute(
            "SELECT * FROM agent_tasks WHERE id=?", (ref,)).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "goal": row["goal"],
                "status": row["status"], "stage": row["stage"],
                "state": json.loads(row["state"] or "{}"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"]}

    def incomplete(self) -> List[dict]:
        rows = self._conn.execute(
            "SELECT id FROM agent_tasks WHERE status='running'"
            " ORDER BY created_at").fetchall()
        return [self.get(r["id"]) for r in rows]  # type: ignore[misc]


class AgentRuntime:
    """Planner/executor/verifier/curator with checkpoint/resume.

    Callables are injected (planner from planner.py, executor wraps
    HumanOperator, curator wraps ProfileMemory) so tests run with
    fakes and no model, browser or desktop is touched.
    """

    def __init__(self, profile_dir: Path, *,
                 planner: Callable[[str], Awaitable[Dict[str, Any]]],
                 executor: Callable[[Dict[str, Any]],
                                    Awaitable[Dict[str, Any]]],
                 verifier: Optional[Callable[[Dict[str, Any],
                                              Dict[str, Any]], bool]] = None,
                 curator: Optional[Callable[[str, Dict[str, Any]],
                                            None]] = None) -> None:
        self.store = CheckpointStore(profile_dir)
        self.planner = planner
        self.executor = executor
        self.verifier = verifier or self._default_verify
        self.curator = curator
        self._gui_lock = asyncio.Lock()   # one pair of hands

    @staticmethod
    def _default_verify(plan: Dict[str, Any],
                        result: Dict[str, Any]) -> bool:
        """Evidence, not hope: ok flag plus per-step evidence."""
        if not result.get("ok"):
            return False
        steps = result.get("steps") or []
        return all(s.get("ok") for s in steps) if steps else True

    async def run_goal(self, goal: str,
                       task_id: Optional[str] = None) -> dict:
        ref = task_id or self.store.create(goal)
        state: Dict[str, Any] = {}
        existing = self.store.get(ref)
        if existing and existing["state"]:
            state = existing["state"]     # resume: keep finished stages

        try:
            if "plan" not in state:
                state["plan"] = await self.planner(goal)
                self.store.checkpoint(ref, "plan", state)
            if "result" not in state:
                async with self._gui_lock:   # GUI serialised, always
                    state["result"] = await self.executor(state["plan"])
                self.store.checkpoint(ref, "execute", state)
            if "verified" not in state:
                state["verified"] = bool(
                    self.verifier(state["plan"], state["result"]))
                self.store.checkpoint(ref, "verify", state)
            if "curated" not in state:
                if self.curator is not None:
                    self.curator(goal, state)
                state["curated"] = True
                self.store.checkpoint(ref, "curate", state)
        except Exception as exc:
            self.store.checkpoint(ref, state.get("_stage", ""),
                                  state, status="error")
            return {"id": ref, "goal": goal, "status": "error",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "state": state}
        status = "done" if state["verified"] else "unverified"
        self.store.checkpoint(ref, "curate", state, status=status)
        return {"id": ref, "goal": goal, "status": status,
                "verified": state["verified"], "state": state}

    async def resume_incomplete(self) -> List[dict]:
        """After a crash/sleep: finish what was started, in order."""
        results = []
        for task in self.store.incomplete():
            results.append(await self.run_goal(task["goal"],
                                               task_id=task["id"]))
        return results

    async def research_parallel(
            self, queries: List[str],
            researcher: Callable[[str], Awaitable[Any]]) -> List[Any]:
        """Reading fans out; only GUI hands are serialised."""
        return list(await asyncio.gather(
            *(researcher(q) for q in queries)))

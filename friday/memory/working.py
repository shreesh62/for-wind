"""Working Memory — current task context and active state.

The fastest memory tier. Holds:
- Current goal being pursued
- Active task plan steps
- Recent perception snapshots (last N)
- Conversation buffer (last N turns)
- Active constraints and preferences

Volatile: clears between sessions (or on explicit reset).
Capacity: small and focused (not a dumping ground).
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional

from friday.memory.interfaces import finite_float, safe_count, safe_int


@dataclass
class ConversationTurn:
    """A single conversation exchange."""

    user: str
    assistant: str
    timestamp: float = 0.0
    mode: str = "jarvis"  # "jarvis" or "friday"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.user = ("" if self.user is None
                     else str(self.user))[:20000]
        self.assistant = ("" if self.assistant is None
                          else str(self.assistant))[:20000]
        self.mode = (self.mode[:64]
                     if isinstance(self.mode, str) and self.mode
                     else "jarvis")
        self.timestamp = finite_float(self.timestamp, 0.0)
        if not self.timestamp:
            self.timestamp = time.time()
        if not isinstance(self.metadata, dict):
            self.metadata = {}


@dataclass
class ActiveGoal:
    """The currently active goal being pursued."""

    text: str
    intent: str = ""
    started_at: float = 0.0
    steps_total: int = 0
    steps_completed: int = 0
    status: str = "active"  # active, paused, completed, failed

    def __post_init__(self):
        self.text = ("" if self.text is None
                     else str(self.text))[:20000]
        self.started_at = finite_float(self.started_at, 0.0)
        self.steps_total = safe_int(self.steps_total, 0, lo=0)
        self.steps_completed = safe_int(
            self.steps_completed, 0, lo=0,
            hi=self.steps_total if self.steps_total else 0)


class WorkingMemory:
    """Fast, volatile memory for current task context.

    This is the "RAM" of FRIDAY — holds everything needed for
    the current interaction without hitting disk.

    Usage:
        wm = WorkingMemory()
        wm.add_turn("Open Chrome", "Opening Chrome now.")
        wm.set_goal(ActiveGoal(text="Open Chrome and search"))
        context = wm.get_context_for_llm()
    """

    # Context vars are the one unbounded dict in this tier;
    # cap keys (oldest evicted) like turns/snapshots are capped.
    _MAX_CONTEXT_VARS = 256

    def __init__(self, max_turns: int = 10, max_snapshots: int = 3) -> None:
        # Negative/NaN caps crashed deque or silently discarded
        # every turn; a cap below 1 means the default bound.
        self._max_turns = safe_int(max_turns, 10, lo=1, hi=10000)
        self._max_snapshots = safe_int(max_snapshots, 3, lo=1,
                                       hi=1000)
        self._turns: Deque[ConversationTurn] = deque(
            maxlen=self._max_turns)
        self._active_goal: Optional[ActiveGoal] = None
        self._state_snapshots: Deque[Dict] = deque(
            maxlen=self._max_snapshots)
        self._context_vars: Dict[str, Any] = {}
        self._session_start = time.time()

    @property
    def active_goal(self) -> Optional[ActiveGoal]:
        return self._active_goal

    @property
    def turn_count(self) -> int:
        return len(self._turns)

    @property
    def recent_turns(self) -> List[ConversationTurn]:
        return list(self._turns)

    def add_turn(self, user: str, assistant: str, mode: str = "jarvis") -> None:
        """Record a conversation turn."""
        self._turns.append(ConversationTurn(
            user=user,
            assistant=assistant,
            mode=mode,
        ))

    def set_goal(self, goal: ActiveGoal) -> None:
        """Set the current active goal."""
        goal.started_at = finite_float(goal.started_at, 0.0)
        if not goal.started_at:
            goal.started_at = time.time()
        self._active_goal = goal

    def clear_goal(self) -> None:
        """Clear the active goal (completed or abandoned)."""
        self._active_goal = None

    def add_state_snapshot(self, snapshot: Dict) -> None:
        """Store a perception snapshot for context."""
        if not isinstance(snapshot, dict):
            return
        # Bounded shallow copy: deque caps count, not size --
        # one huge snapshot otherwise lives for the session.
        bounded: Dict[str, Any] = {}
        for key, value in list(snapshot.items())[:128]:
            name = str(key)
            if len(name) > 200:
                # Truncation collided distinct long keys;
                # a digest suffix keeps them distinct.
                import hashlib as _hl
                name = name[:160] + ":" + _hl.sha256(
                    name.encode("utf-8", "surrogatepass")
                ).hexdigest()[:32]
            if isinstance(value, bool) or value is None:
                clean = value
            elif isinstance(value, str):
                clean = value[:4000]
            elif isinstance(value, (int, float)):
                # NaN/huge-int snapshot numbers poisoned
                # later JSON/context rendering.
                clean = finite_float(value, float("nan"))
                if clean != clean or abs(clean) > 1e15:
                    clean = "<number withheld>"
            else:
                clean = f"<{type(value).__name__} withheld>"
            bounded[name] = clean
        bounded["_captured_at"] = time.time()
        self._state_snapshots.append(bounded)

    @staticmethod
    def _context_key(key: Any) -> str:
        name = str(key)
        if len(name) <= 500:
            return name
        # Truncating collided keys differing past 500 chars
        # and get_context (untruncated) could never find
        # them; digest both sides identically.
        import hashlib as _hl
        return name[:400] + ":" + _hl.sha256(
            name.encode("utf-8", "surrogatepass")).hexdigest()

    def set_context(self, key: str, value: Any) -> None:
        """Set a context variable (preferences, constraints)."""
        if isinstance(value, str):
            value = value[:100000]
        elif isinstance(value, (list, tuple, dict)):
            # Container values were retained unbounded/live.
            import copy as _copy
            try:
                value = _copy.deepcopy(value)
            except Exception:
                value = f"<{type(value).__name__} withheld>"
            else:
                import json as _json
                try:
                    if len(_json.dumps(
                            value, default=str)) > 100000:
                        value = "<oversized value withheld>"
                except (TypeError, ValueError, RecursionError):
                    value = "<unserialisable value withheld>"
        self._context_vars[self._context_key(key)] = value
        while len(self._context_vars) > self._MAX_CONTEXT_VARS:
            self._context_vars.pop(next(iter(self._context_vars)))

    def get_context(self, key: str, default: Any = None) -> Any:
        """Get a context variable."""
        return self._context_vars.get(
            self._context_key(key), default)

    def get_context_for_llm(self, max_turns: int = 5) -> str:
        """Build context string suitable for LLM prompts.

        Includes recent conversation + goal + relevant state.
        Optimized for token efficiency.
        """
        parts: List[str] = []

        def _bounded(text, cap):
            text = str(text or "")
            # Conversation/goal text can carry a pasted
            # secret; LLM context must not echo it onward.
            try:
                from friday.secrets_text import redact
                text = redact(text)
            except Exception:
                text = "[withheld: redaction failed]"
            return text[:cap] + " [truncated]" \
                if len(text) > cap else text

        # Active goal: a completed/failed goal is history,
        # never presented to the LLM as the active goal.
        if self._active_goal and getattr(
                self._active_goal, "status", "active") in (
                "active", "paused"):
            parts.append(
                f"[Active Goal: {_bounded(self._active_goal.text, 2000)}]")
            _total = safe_int(
                self._active_goal.steps_total, 0, lo=0)
            if _total > 0:
                _done = safe_int(
                    self._active_goal.steps_completed, 0,
                    lo=0, hi=_total)
                parts.append(f"[Progress: {_done}/{_total}]")

        # Recent conversation. max_turns=0 sliced [-0:] == the
        # WHOLE buffer and negative read from the end; clamp.
        k = safe_count(max_turns, 0, cap=self._max_turns)
        turns = list(self._turns)[-k:] if k else []
        if turns:
            for turn in turns:
                parts.append(f"User: {_bounded(turn.user, 4000)}")
                parts.append(
                    f"Assistant: {_bounded(turn.assistant, 4000)}")

        # Latest state snapshot (compact)
        if self._state_snapshots:
            latest = self._state_snapshots[-1]
            window = latest.get("window")
            url = latest.get("browser_url")
            if window:
                parts.append(f"[Window: {_bounded(window, 500)}]")
            if url:
                # URL userinfo/query/fragment can carry
                # credentials and tokens; the LLM context only
                # needs scheme/host/path.
                from urllib.parse import urlparse, urlunparse
                raw = str(url)[:2000]
                try:
                    parsed = urlparse(raw)
                    # Path segments carry reset/verify tokens too:
                    # redact token-shaped or long opaque segments.
                    import re as _re
                    segments = []
                    _prev_secret = False
                    for seg in parsed.path.split("/"):
                        _is_secret_label = bool(_re.search(
                            r"(?i)token|secret|reset|verify|"
                            r"password|otp|session", seg))
                        # The segment AFTER a reset/verify label
                        # is the credential, however short.
                        if len(seg) >= 20 or _is_secret_label \
                                or (_prev_secret and seg):
                            segments.append("[redacted]")
                        else:
                            segments.append(seg)
                        _prev_secret = _is_secret_label
                    safe_path = "/".join(segments)
                    safe_url = urlunparse((
                        parsed.scheme, parsed.hostname or "",
                        safe_path, "", "", "")) \
                        if parsed.hostname else \
                        raw.split("?")[0].split("#")[0]
                except ValueError:
                    safe_url = raw.split("?")[0].split("#")[0]
                parts.append(f"[URL: {safe_url[:500]}]")

        return "\n".join(parts)

    def reset(self) -> None:
        """Full reset of working memory (new session)."""
        self._turns.clear()
        self._active_goal = None
        self._state_snapshots.clear()
        self._context_vars.clear()
        self._session_start = time.time()

"""Ch 17/20 — CheckpointManager: save/restore kernel state via the EventStore."""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Optional, Tuple

from friday.events.store import EventStore


class CheckpointManager:
    """Coordinates state snapshots against the append-only event log."""

    def __init__(
        self,
        store: EventStore,
        state_provider: Callable[[], Dict[str, Any]],
        auto_checkpoint_every: int = 0,
    ) -> None:
        self._store = store
        self._state_provider = state_provider
        # Only a genuine positive int enables auto-checkpoint;
        # "2"/True/2.5/NaN are corrupt config, not a threshold.
        self._auto_every = auto_checkpoint_every \
            if isinstance(auto_checkpoint_every, int) \
            and not isinstance(auto_checkpoint_every, bool) \
            and 0 < auto_checkpoint_every <= 10 ** 9 else 0
        self._lock = threading.Lock()
        self._save_cond = threading.Condition(self._lock)
        self._save_owner = None
        self._events_since_checkpoint = 0
        self._last_checkpoint_path: Optional[str] = None

    @property
    def last_checkpoint_path(self) -> Optional[str]:
        with self._lock:
            return self._last_checkpoint_path

    def save(self, at_logical_time: int) -> str:
        if not isinstance(at_logical_time, int) \
                or isinstance(at_logical_time, bool) \
                or at_logical_time < 0:
            raise ValueError("invalid checkpoint logical time")
        if at_logical_time > 2 ** 62:
            raise ValueError("invalid checkpoint logical time")
        # Serialise saves WITHOUT holding the state lock over
        # the provider/store callbacks: a callback that waits
        # on another thread needing notify_event/save must not
        # deadlock, and a re-entrant save from inside a
        # callback is refused honestly instead of corrupting
        # the counter/path ordering.
        me = threading.get_ident()
        with self._save_cond:
            if self._save_owner == me:
                raise RuntimeError(
                    "re-entrant checkpoint save from inside a "
                    "checkpoint callback refused")
            while self._save_owner is not None:
                self._save_cond.wait()
            self._save_owner = me
        try:
            state = self._state_provider()
            if not isinstance(state, dict):
                raise TypeError("checkpoint state is not a dict")
            path = self._store.checkpoint(state, at_logical_time)
            if not isinstance(path, str) or not path \
                    or len(path) > 4096:
                raise TypeError("checkpoint store returned no path")
        finally:
            with self._save_cond:
                self._save_owner = None
                self._save_cond.notify_all()
        with self._lock:
            self._last_checkpoint_path = path
            self._events_since_checkpoint = 0
        return path

    def load(self, path: str) -> Tuple[Dict[str, Any], int]:
        if not isinstance(path, str) or not path or len(path) > 4096:
            raise ValueError("checkpoint path must be a non-empty string")
        loaded = self._store.load_checkpoint(path)
        if not isinstance(loaded, (tuple, list)) or len(loaded) != 2:
            raise TypeError("checkpoint store returned malformed load")
        state, logical_time = loaded
        if not isinstance(state, dict):
            raise TypeError("checkpoint state is not a dict")
        if isinstance(logical_time, bool) or not isinstance(
                logical_time, int) or logical_time < 0 \
                or logical_time > 2 ** 62:
            raise TypeError("checkpoint logical time malformed")
        return state, logical_time

    def notify_event(self, at_logical_time: int) -> Optional[str]:
        """Record an event; auto-checkpoint when the threshold is reached."""
        if not isinstance(at_logical_time, int) \
                or isinstance(at_logical_time, bool) \
                or at_logical_time < 0:
            raise ValueError("invalid checkpoint logical time")
        if at_logical_time > 2 ** 62:
            raise ValueError("invalid checkpoint logical time")
        with self._lock:
            # Post-construction mutation: a corrupt counter or
            # threshold must not crash notify or fabricate a save.
            _count = self._events_since_checkpoint
            self._events_since_checkpoint = _count + 1 \
                if isinstance(_count, int) \
                and not isinstance(_count, bool) \
                and 0 <= _count <= 10 ** 12 else 1
            _every = self._auto_every
            _due = isinstance(_every, int) \
                and not isinstance(_every, bool) \
                and 0 < _every <= 10 ** 9 \
                and self._events_since_checkpoint >= _every
            if _due:
                # Reset before save: a failing save must not
                # retry on every subsequent event forever.
                self._events_since_checkpoint = 0
        # Save outside the state lock (callbacks, see save()).
        return self.save(at_logical_time) if _due else None

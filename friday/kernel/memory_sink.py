"""Ch 14 — MemorySink: a minimal, optional, fail-safe episode-recording seam.

Lets the :class:`~friday.kernel.execution.GoalExecutionRuntime` persist a
completed-goal episode WITHOUT the kernel package importing ``friday.memory``.
The concrete memory backend (e.g. ``FridayMemory``) is injected by the wiring
layer; this adapter calls it via duck typing and never raises.

- No backend ⇒ :meth:`record_episode` is a no-op returning ``False``.
- A backend present ⇒ the first available recording method
  (``record_episode`` / ``add_episode`` / ``record_turn``) is invoked.
- Any backend error is swallowed (returns ``False``) so memory can never break
  goal execution (the 12th law: cognition endures).

Import boundary: standard-library only. No hardcoded application/site names or
URLs (Axiom 15).
"""

from __future__ import annotations

import threading
from collections import OrderedDict


def _redacted_bounded(value, limit):
    """Local copy (kernel import boundary): redact before
    truncating, bounded window, partial secret token dropped."""
    if not isinstance(value, str) or isinstance(limit, bool) \
            or not isinstance(limit, int) or limit <= 0:
        return ""
    import re as _re
    window = value[:limit + 1024]
    parts = _re.split(r"(\s+)", window)
    window = "".join(
        part[:1000] if len(part) > 1000 and not part.isspace()
        else part for part in parts)
    try:
        from friday.secrets_text import redact as _redact
        result = _redact(window)[:limit]
    except Exception:  # noqa: BLE001
        return ""
    if len(value) > limit and result and not result[-1].isspace():
        tail = result.rsplit(None, 1)[-1]
        if any(ch.isdigit() for ch in tail) or \
                any(ch in tail for ch in "-_=/+:@"):
            result = result[:len(result) - len(tail)].rstrip()
    return result

from typing import Any, Dict


def _error_note(exc: BaseException, prefix: str) -> str:
    # Exception text can embed the episode (personal content,
    # a secret); carry only a redacted, bounded form. Local
    # copy: this module stays stdlib-only at import time.
    try:
        from friday.exc_note import exc_note
        detail = exc_note(exc)[:300]
    except Exception:
        detail = type(exc).__name__
    return f"{prefix}: {detail}"


def _clean_episode(episode: Dict[str, Any]) -> Dict[str, Any]:
    """Bounded copy with secret shapes redacted: episodes
    are persisted, so a pasted credential in a goal/summary
    must not be stored verbatim. Redaction happens BEFORE
    truncation (a cut secret token leaks its prefix), keys are
    redacted too, key collisions after cleaning never silently
    overwrite, and dropped/truncated content is marked."""
    try:
        from friday.secrets_text import redact_obj
    except Exception:
        out = dict(list(episode.items())[:64])
        if len(episode) > 64:
            out["_truncated"] = True
        return out
    out: Dict[str, Any] = {}
    truncated = len(episode) > 64
    for key, value in list(episode.items())[:64]:
        name = _redacted_bounded(str(key), 100)
        if name in out:
            # Two distinct keys cleaning to one name: keep both
            # under a suffixed name instead of overwriting.
            truncated = True
            suffix = 2
            while f"{name}#{suffix}" in out:
                suffix += 1
            name = f"{name}#{suffix}"
        if isinstance(value, str):
            if len(value) > 20000:
                truncated = True
            out[name] = _redacted_bounded(value, 20000)
        elif isinstance(value, (dict, list, tuple)):
            try:
                out[name] = redact_obj(value)
            except Exception:
                out[name] = "[withheld]"
        elif isinstance(value, bool) or value is None:
            out[name] = value
        elif isinstance(value, (int, float)):
            import math as _math
            try:
                _num = float(value)
            except (OverflowError, ValueError):
                _num = float("nan")
            out[name] = _num if _math.isfinite(_num) else None
        else:
            out[name] = f"<{type(value).__name__} withheld>"
    if truncated:
        out["_truncated"] = True
    return out


class MemorySink:
    """Ch 14 — duck-typed, fail-safe episode recorder (optional backend)."""

    # Recording methods tried in order on the injected backend.
    _CANDIDATE_METHODS = ("record_episode", "add_episode", "record_turn")

    def __init__(self, friday_memory: Any = None) -> None:
        self._backend = friday_memory
        self.last_error = ""
        self._seen_ids: "OrderedDict[str, None]" = OrderedDict()
        self._seen_lock = threading.Lock()

    def record_episode(self, episode: Dict[str, Any]) -> bool:
        """Record ``episode`` via the backend. Returns success; never raises."""
        if not isinstance(episode, dict):
            self.last_error = "episode is not a dict"
            return False
        # Idempotency: a retried record of the same episode
        # id is one episode, not double evidence. Bounded.
        _eid_raw = episode.get("id")
        if _eid_raw is None:
            _eid_raw = episode.get("event_id")
        _eid = None
        if isinstance(_eid_raw, str) and _eid_raw:
            if len(_eid_raw) <= 512:
                _eid = _eid_raw
            else:
                # Overlong ids still dedupe, by hash, instead of
                # recording the same episode twice.
                import hashlib as _hashlib
                _eid = "sha256:" + _hashlib.sha256(
                    _eid_raw.encode("utf-8", "replace")).hexdigest()
        elif isinstance(_eid_raw, int) and not isinstance(
                _eid_raw, bool):
            _eid = f"int:{_eid_raw}"
        # Reserve the id atomically BEFORE the backend call:
        # two concurrent deliveries of one episode must not
        # both pass the dedupe check and double-record. A
        # failed record releases the reservation (retryable);
        # a concurrent duplicate sees the reservation and is
        # the same episode, not a second one.
        if _eid is not None:
            with self._seen_lock:
                if _eid in self._seen_ids:
                    self.last_error = ""
                    return True
                self._seen_ids[_eid] = None
                while len(self._seen_ids) > 4096:
                    self._seen_ids.popitem(last=False)

        def _release():
            if _eid is not None:
                with self._seen_lock:
                    self._seen_ids.pop(_eid, None)
        episode = _clean_episode(episode)
        backend = self._backend
        if backend is None:
            _release()
            self.last_error = "no memory backend"
            return False
        for method_name in self._CANDIDATE_METHODS:
            # getattr itself can raise (a backend property/descriptor
            # that blows up on access); that must not escape either,
            # and a later candidate may still work.
            try:
                method = getattr(backend, method_name, None)
            except Exception as exc:  # noqa: BLE001 - never raises
                self.last_error = _error_note(
                    exc, f"memory backend {method_name} access failed")
                continue
            if not callable(method):
                continue
            try:
                result = method(episode)
            except Exception as exc:  # noqa: BLE001 - never propagate
                _release()
                self.last_error = _error_note(
                    exc, f"memory record via {method_name} failed")
                return False
            # Only True/None (void backends) count as recorded;
            # False/"false"/0/1/"ok" are failure or unknown.
            if result is not True and result is not None:
                _release()
                self.last_error = (
                    f"memory record via {method_name} "
                    "reported failure")
                return False
            self.last_error = ""
            return True
        _release()
        self.last_error = "memory backend has no recording method"
        return False

"""Singular JARVIS wiring for the legacy API surface.

One brain, one memory, one governance path:

- Production (``ctx.panel_injected``): /api/command and /api/ws
  execute through ``PanelState.conversation`` (kill/pause/
  secret/approval governance inside), /api/memory reads/writes
  the profile-scoped ProfileMemory + consent-gated MemoryBrain,
  and the kernel/bridge operator recalls/records through
  :class:`SingularMemory` over that same profile memory.
  Forget-everything therefore covers every lane; there is no
  global cwd-relative FridayMemory in production.
- Compatibility (bridge/memory injected without a panel, e.g.
  unit tests): the old duck-typed bridge/memory behaviour is
  preserved, but always in a threadpool so the event loop —
  and with it kill/pause/health — stays reachable.
"""

from __future__ import annotations

from itertools import islice
from types import SimpleNamespace
from typing import Any, Dict, Optional
from friday.api.dependencies import (
    clean_str, explicit_failure_value, explicit_true_value,
    json_safe_bounded,
    redact_text_bounded, strict_bool, strict_int)
from friday.exc_note import exc_note


class _Context:
    def __init__(self, text: str):
        self._text = text

    def to_prompt_string(self) -> str:
        return self._text


class SingularMemory:
    """Operator/kernel memory seam over the panel's profile memory.

    Duck-types the FridayMemory surface the operator, kernel
    MemorySink and legacy routes used (get_context, record_turn,
    record_episode, remember_fact, get_statistics, working.
    active_goal) without a second store: reads/writes land in
    ProfileMemory (profile-scoped, secret-refusing, forget-
    covered) and recall additionally consults the consent-gated
    MemoryBrain.
    """

    def __init__(self, panel: Any):
        self.panel = panel
        self._active_goal: Optional[str] = None
        self._working_turns: list = []

    # -- recall -------------------------------------------------
    def get_context(self, query: str) -> _Context:
        lines = []
        memory = getattr(self.panel, "memory", None)
        if memory is not None and isinstance(query, str) and query:
            try:
                hits = memory.search(query, limit=8) or []
                for hit in islice(hits, 64) if not isinstance(
                        hits, (str, bytes, dict)) else []:
                    if isinstance(hit, dict) \
                            and isinstance(hit.get("text"), str) \
                            and hit["text"]:
                        from friday.secrets_text import (
                            contains_secret)
                        # Stored secret-bearing text must not be
                        # injected into a model prompt.
                        if not contains_secret(hit["text"]):
                            lines.append(f"- {hit['text'][:1000]}")
            except Exception as exc:
                # A broken profile store is unknown recall,
                # not a crash of every command that asks.
                self.last_recall_error = type(exc).__name__
        brain = getattr(self.panel, "memory_brain", None)
        if brain is not None and isinstance(query, str) and query:
            try:
                recalled = brain.recall(query, limit=8)
                items = recalled.get("items", []) \
                    if isinstance(recalled, dict) else []
                for item in items[:64] if isinstance(items, list) \
                        else []:
                    if not isinstance(item, dict):
                        continue
                    text = item.get("text") or item.get("content")
                    if isinstance(text, str) and text:
                        from friday.secrets_text import (
                            contains_secret)
                        if not contains_secret(text):
                            lines.append(f"- {text[:1000]}")
            except Exception as exc:
                self.last_recall_error = type(exc).__name__
        # Dedupe, keep order, bound prompt size.
        seen, out = set(), []
        for line in lines:
            if line not in seen:
                seen.add(line)
                out.append(line)
        return _Context("\n".join(out[:12])[:4000])

    # -- recording ----------------------------------------------
    def record_turn(self, user_text: str = "",
                    assistant_response: str = "", **_kw) -> None:
        memory = getattr(self.panel, "memory", None)
        if memory is None:
            return
        # ProfileMemory redacts secret-bearing events itself.
        memory.add_event(
            f"User: {clean_str(user_text, limit=4000)}\n"
            f"Assistant: {clean_str(assistant_response, limit=4000)}",
            kind="turn", source="legacy-api")

    def record_episode(self, episode: Any = None, **kw) -> None:
        data = episode if isinstance(episode, dict) else kw
        memory = getattr(self.panel, "memory", None)
        if memory is None:
            return
        goal = clean_str(data.get("goal"), limit=1000)
        summary = clean_str(data.get("summary"), limit=4000)
        memory.add_event(f"Goal: {goal}\nOutcome: {summary}",
                         kind="task", source="kernel")

    add_episode = record_episode

    def remember_fact(self, content: str,
                      category: str = "general") -> Optional[str]:
        memory = getattr(self.panel, "memory", None)
        if memory is None:
            raise RuntimeError("profile memory not available")
        if not isinstance(content, str) or not content.strip() \
                or len(content) > 4000:
            raise ValueError("fact content must be short text")
        if not isinstance(category, str) \
                or not category.replace("_", "").replace(
                    "-", "").isalnum() or len(category) > 64:
            category = "general"
        # Raises ValueError on secret-bearing text.
        return memory.add_fact(
            content, source=f"legacy-api:{category}")

    # -- tier views over the singular store ---------------------
    # The retired JSON tier stores (friday.memory.episodic /
    # semantic / procedural / working) duplicated ProfileMemory
    # kinds + MemoryBrain's own tiers, so the tiers live here as
    # views: episodic=event, semantic=fact, procedural=
    # preference, working=volatile goal/turns. One store, so
    # store/recall/scoped-forget/forget-everything, the secret
    # screen and profile persistence all cover every tier, and
    # build_retrieval_router registers <tier>._store.retrieve
    # over the same rows. Brain content is NOT read here: its
    # per-domain consent gate stays on the brain recall lane.
    def _tier_hits(self, kind, query, top_k):
        top_k = strict_int(top_k, lo=1, hi=50) or 5
        memory = getattr(self.panel, "memory", None)
        if memory is None or not isinstance(query, str) \
                or not query:
            return []
        hits = memory.search(query, limit=500) or []
        return [h for h in islice(
            hits, 500) if isinstance(h, dict)
            and h.get("kind") == kind
            and isinstance(h.get("text"), str)][:top_k]

    def _tier_view(self, kind, tier_name):
        owner = self

        class _Store:
            def retrieve(self, query, top_k=5):
                from friday.memory.interfaces import (
                    MemoryEntry, MemoryTier)
                return [
                    MemoryEntry(
                        content=redact_text_bounded(
                            h.get("text"), limit=4000),
                        tier=MemoryTier(tier_name),
                        timestamp=h.get("ts") or 0.0,
                        entry_id=clean_str(h.get("id"),
                                           limit=200),
                        metadata={"store": "profile"})
                    for h in owner._tier_hits(kind, query, top_k)]

        class _View:
            _store = _Store()

            def recall(self, query, top_k=5):
                return [SimpleNamespace(
                    user_text=redact_text_bounded(
                        h.get("text"), limit=4000),
                    assistant_response="",
                    content=redact_text_bounded(
                        h.get("text"), limit=4000),
                    timestamp=h.get("ts") or 0.0,
                    mode=clean_str(h.get("source"), limit=64)
                    or tier_name,
                    action_type="", action_success=None,
                    category=clean_str(h.get("source"),
                                       limit=64) or "general",
                    confidence=1.0)
                    for h in owner._tier_hits(kind, query, top_k)]

            search = recall

            def recent(self, limit=10):
                limit = strict_int(limit, lo=0, hi=100)
                if limit is None:
                    limit = 10
                memory = getattr(owner.panel, "memory", None)
                if memory is None or limit == 0:
                    return []
                items = memory.list_items(kind, limit=limit) or []
                return [SimpleNamespace(
                    user_text=redact_text_bounded(
                        i.get("text"), limit=4000),
                    assistant_response="",
                    content=redact_text_bounded(
                        i.get("text"), limit=4000),
                    timestamp=i.get("ts") or 0.0,
                    mode=clean_str(i.get("source"), limit=64)
                    or tier_name,
                    action_type="", action_success=None,
                    category="general", confidence=1.0)
                    for i in islice(items, limit)
                    if isinstance(i, dict)]

            def record(self, episode=None, **kw):
                # Episodic write: ProfileMemory redacts
                # secret-bearing events itself.
                owner.record_episode(episode, **kw)

            def add_fact(self, content, category="general"):
                # Semantic write: raises on secret-bearing text.
                if kind != "fact":
                    raise ValueError(
                        "add_fact is the semantic tier write")
                return owner.remember_fact(content, category)

            def record_preference(self, key, value):
                # Procedural write: set_preference refuses
                # secret keys/values.
                if kind != "preference":
                    raise ValueError(
                        "record_preference is the procedural "
                        "tier write")
                memory = getattr(owner.panel, "memory", None)
                if memory is None:
                    raise RuntimeError(
                        "profile memory not available")
                memory.set_preference(
                    key, value, source="legacy-api:procedural")

            def clear(self):
                """Scoped forget for this tier only; returns the
                number of rows actually deleted."""
                memory = getattr(owner.panel, "memory", None)
                if memory is None:
                    return 0
                deleted = 0
                # Bounded batches: list_items caps at 1000.
                for _ in range(100):
                    items = memory.list_items(
                        kind, limit=1000) or []
                    batch = [i for i in islice(items, 1000)
                             if isinstance(i, dict)
                             and isinstance(i.get("id"), str)
                             and i["id"]]
                    if not batch:
                        break
                    progressed = 0
                    for item in batch:
                        if memory.delete(kind, item["id"]):
                            deleted += 1
                            progressed += 1
                    if not progressed:
                        break
                return deleted

            @property
            def total(self):
                memory = getattr(owner.panel, "memory", None)
                if memory is None:
                    return 0
                counts = memory.counts()
                value = counts.get(kind) \
                    if isinstance(counts, dict) else None
                return value if isinstance(value, int) \
                    and not isinstance(value, bool) \
                    and value >= 0 else 0

        return _View()

    @property
    def episodic(self):
        return self._tier_view("event", "episodic")

    @property
    def semantic(self):
        return self._tier_view("fact", "semantic")

    @property
    def procedural(self):
        return self._tier_view("preference", "procedural")

    # -- working view (volatile; no second persistent store) ----
    @property
    def working(self):
        owner = self
        panel = self.panel
        active = None
        tasks = getattr(panel, "tasks", None)
        for task in islice(tasks.values(), 10000) \
                if isinstance(tasks, dict) else []:
            if getattr(task, "status", "") in (
                    "running", "queued", "waiting_approval"):
                active = SimpleNamespace(
                    text=clean_str(getattr(task, "goal", None),
                                   limit=1000),
                    steps_total=0, steps_completed=0,
                    status=getattr(task, "status", ""))
                break
        if active is None and self._active_goal:
            active = SimpleNamespace(
                text=self._active_goal, steps_total=0,
                steps_completed=0, status="running")

        class _Working:
            active_goal = active

            @property
            def recent_turns(self):
                return list(owner._working_turns)

            @property
            def turn_count(self):
                return len(owner._working_turns)

            def add_turn(self, user, assistant, mode="jarvis"):
                from friday.secrets_text import contains_secret
                user = clean_str(user, limit=4000)
                assistant = clean_str(assistant, limit=4000)
                if contains_secret(user) \
                        or contains_secret(assistant):
                    user = assistant = "[redacted]"
                owner._working_turns.append(SimpleNamespace(
                    user=user, assistant=assistant,
                    mode=clean_str(mode, limit=64) or "jarvis"))
                del owner._working_turns[:-20]

            def set_goal(self, goal):
                text = goal if isinstance(goal, str) else \
                    getattr(goal, "text", None)
                owner.set_active_goal(text or "")

            def clear_goal(self):
                owner.complete_goal()

            def reset(self):
                owner.complete_goal()
                owner._working_turns.clear()

        return _Working()

    def set_active_goal(self, goal: str) -> None:
        self._active_goal = clean_str(goal, limit=1000) or None

    def complete_goal(self) -> None:
        self._active_goal = None

    def get_statistics(self) -> Dict[str, Any]:
        memory = getattr(self.panel, "memory", None)
        brain = getattr(self.panel, "memory_brain", None)
        if memory is None and brain is None:
            # Not a profile store with zero counts: no store.
            return {"available": False,
                    "reason": "profile memory not wired"}
        stats: Dict[str, Any] = {"store": "profile"}
        if memory is not None:
            try:
                counts = memory.counts()
                stats["profile"] = json_safe_bounded(counts) \
                    if isinstance(counts, dict) else {
                        "available": False,
                        "reason": "counts not a mapping"}
            except Exception as exc:
                stats["profile_error"] = exc_note(exc)
        if brain is not None:
            try:
                counts = brain.counts()
                stats["brain"] = json_safe_bounded(counts) \
                    if isinstance(counts, dict) else {
                        "available": False,
                        "reason": "counts not a mapping"}
            except Exception as exc:
                stats["brain_error"] = exc_note(exc)
        return stats


def legacy_command_refusal(ctx, text: str):
    """Kill/pause/secret refusal for the compatibility bridge
    lane. The singular conversation lane applies its own
    governance (control intents like reset-kill stay usable),
    so this is only for bridge-only wiring."""
    panel = getattr(ctx, "panel", None)
    if panel is not None:
        # Canonical (friday.kill_control): tripped blocks and
        # corrupt/unknown kill state blocks exactly like
        # tripped.  This lane executes via the bridge, so
        # unknown state must fail closed here too, not only
        # at downstream gates it bypasses.
        from friday.kill_control import kill_state
        _kill = kill_state(panel)
        if _kill is True:
            return ("kill switch is tripped; legacy command lane "
                    "refused (reset it in the panel/conversation)")
        if _kill is None:
            return ("kill switch state is unknown; legacy "
                    "command lane refused")
    daemon = getattr(panel, "daemon", None)
    if getattr(panel, "paused", False) is True or (
            daemon is not None
            and getattr(daemon, "paused", False) is True):
        return "JARVIS is paused; legacy command lane refused"
    from friday.secrets_text import contains_secret
    if contains_secret(text or ""):
        return ("secret value in command text; refused and not "
                "sent to a model/operator (use credential broker)")
    return None


# Conversation statuses that are failures (error carries the
# answer); every other non-"done" status (queued, clarify,
# confirm, partial, unverified, unknown, ...) is ok=False with
# its real status preserved and no fabricated success/error.
def _explicit_false(value) -> bool:
    """False in any explicit spelling: False, 0, "false"."""
    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0 or value != value
    return isinstance(value, str) and \
        value.strip().lower() in (
            "false", "failed", "error", "no", "off", "none",
            "never", "not_done", "unverified")


def _benign_error_value(value) -> bool:
    if value in (None, "", [], {}):
        return True
    if isinstance(value, str):
        import re as _re
        norm = _re.sub(r"[^a-z0-9]+", "_",
                       value.strip().lower()).strip("_")
        return norm in ("false", "no", "none", "0",
                        "no_error", "no_errors", "error_free",
                        "not_failed", "no_failure",
                        "no_failures", "failure_free")
    return False


_FAILED_STATUSES = ("error", "failed", "killed", "refused",
                    "paused", "denied", "no_model",
                    "needs_surface", "cancelled", "emergency")


def execute_text(ctx, text: str, *, wake_word=None,
                 metadata=None, session: str = "legacy-api") -> dict:
    """Execute one command synchronously (call in a threadpool).

    Returns a normalized dict for CommandResponse / WS payloads.
    Concurrency is bounded by ctx.command_slots when present:
    excess commands return status "busy" immediately instead of
    queueing without bound behind long work.
    """
    slots = getattr(ctx, "command_slots", None)
    acquired = False
    if slots is not None:
        try:
            # Only a real True acquires: "false"/1 from a
            # corrupt semaphore must not run unbounded work.
            acquired = slots.acquire(blocking=False) is True
        except Exception:
            acquired = False
    if slots is not None and not acquired:
        return {"ok": False, "text": "",
                "error": "too many commands in flight; "
                         "try again shortly",
                "mode": "jarvis", "complexity": 0,
                "handled": False, "verified": None,
                "status": "busy"}
    try:
        return _execute_text(ctx, text, wake_word=wake_word,
                             metadata=metadata, session=session)
    finally:
        if slots is not None and acquired:
            try:
                slots.release()
            except Exception:
                pass  # release failure must not mask the result


def _execute_text(ctx, text, *, wake_word=None, metadata=None,
                  session="legacy-api") -> dict:
    session = clean_str(session, limit=64,
                        default="legacy-api") or "legacy-api"
    text = (text or "").strip() if isinstance(text, str) else ""
    if not text:
        return {"ok": False, "text": "", "error": "empty command",
                "mode": "jarvis", "complexity": 0, "handled": False,
                "verified": None, "status": "empty"}
    if len(text) > 4000:
        return {"ok": False, "text": "",
                "error": "command too long (4000 char limit)",
                "mode": "jarvis", "complexity": 0,
                "handled": False, "verified": None,
                "status": "too_long"}
    if wake_word is not None and not isinstance(wake_word, str):
        wake_word = None
    from friday.secrets_text import contains_secret
    if contains_secret(text):
        refusal = ("secret value in command text; refused and "
                   "not sent to a model/operator (use credential "
                   "broker)")
        return {"ok": False, "text": refusal, "error": refusal,
                "mode": "jarvis", "complexity": 0, "handled": True,
                "verified": None, "status": "refused"}

    panel = getattr(ctx, "panel", None)
    if getattr(ctx, "panel_injected", False) is True \
            and panel is not None \
            and getattr(panel, "conversation", None) is not None:
        result = panel.conversation.handle(
            text, session=session, source="legacy-api")
        if not isinstance(result, dict):
            return {"ok": False, "text": "",
                    "error": "conversation returned no typed "
                             "result",
                    "mode": "jarvis", "complexity": 0,
                    "handled": False, "verified": None,
                    "status": "unknown"}
        answer = redact_text_bounded(result.get("answer"),
                                     limit=20000)
        status = result.get("status")
        status = status.strip().lower() \
            if isinstance(status, str) else ""
        raw_error = redact_text_bounded(result.get("error"),
                                        limit=2000)
        if _benign_error_value(result.get("error")):
            raw_error = ""
        contradictory = not _benign_error_value(
                result.get("error")) \
            or not _benign_error_value(result.get("errors")) \
            or any(explicit_true_value(result.get(key))
                   for key in ("truncated", "partial",
                               "failed", "failure", "refused",
                               "denied", "cancelled",
                               "canceled", "killed",
                               "incomplete", "pending",
                               "queued")) \
            or any(isinstance(result.get(key), str)
                   and result[key].strip()
                   and result[key].strip().lower() not in (
                       "done", "completed", "complete",
                       "success", "ok")
                   for key in ("state", "outcome", "verdict")) \
            or any(_explicit_false(result.get(key))
                   or explicit_failure_value(result.get(key))
                   for key in ("ok", "success", "verified",
                               "done", "complete",
                               "completed", "handled"))
        return {
            # Only a completed command is ok. Queued/clarify/
            # confirm/failed/unknown were previously ok=True,
            # and done beside error/ok=False/verified=False is
            # a contradiction, never a fabricated success.
            "ok": status == "done" and not contradictory,
            "text": answer,
            "error": raw_error or (
                answer if status in _FAILED_STATUSES
                or contradictory else None),
            "mode": clean_str(result.get("mode"), limit=64,
                              default="jarvis") or "jarvis",
            "complexity": 0 if result.get("path") == "answer"
            else 2,
            "handled": (strict_bool(result.get("handled"))
                        is True if "handled" in result
                        else bool(status or answer)),
            "verified": strict_bool(result.get("verified")),
            "intent": clean_str(result.get("intent"), limit=128),
            "status": status,
            # Bounded/redacted copy: the raw task dict carried
            # unbounded lists and secret-shaped values out.
            "task": json_safe_bounded(result.get("task"))
            if isinstance(result.get("task"), dict) else None,
        }

    if not getattr(ctx, "bridge", None):
        return {"ok": False, "text": "",
                "error": "Bridge not initialized",
                "mode": "jarvis", "complexity": 0,
                "handled": False, "verified": None,
                "status": "unavailable"}
    refusal = legacy_command_refusal(ctx, text)
    if refusal:
        return {"ok": False, "text": refusal, "error": refusal,
                "mode": "jarvis", "complexity": 0, "handled": True,
                "verified": None, "status": "refused"}
    result = ctx.bridge.process(command=text, wake_word=wake_word,
                                context=metadata)
    if result is None or not hasattr(result, "response"):
        return {"ok": False, "text": "",
                "error": "bridge returned no typed result",
                "mode": "jarvis", "complexity": 0,
                "handled": False, "verified": None,
                "status": "unknown"}
    verified = None
    action_ok = None
    if getattr(result, "action_result", None) is not None:
        verified = strict_bool(
            getattr(result.action_result, "verified", None))
        action_ok = strict_bool(
            getattr(result.action_result, "ok", None))
    handled = strict_bool(getattr(result, "handled", None))
    error = getattr(result, "error", None)
    if error and not isinstance(error, str):
        error = "bridge reported an error"
    error = error if isinstance(error, str) and error \
        and not _benign_error_value(error) else None
    if error:
        from friday.secrets_text import contains_secret
        if contains_secret(error):
            try:
                from friday.escalation.core import redact
                error = redact(error)[:2000]
            except Exception:
                error = "[redacted]"
    raw_status = getattr(result, "status", None)
    # A declared non-done status (queued/partial/unknown/...)
    # is not a completed command however handled reads; no
    # status at all keeps the legacy handled-only reading.
    status_text = raw_status.strip().lower() \
        if isinstance(raw_status, str) else ""
    failed_shape = (
        _explicit_false(getattr(result, "success", None))
        or _explicit_false(getattr(result, "ok", None))
        or _explicit_false(getattr(result, "done", None))
        or _explicit_false(getattr(result, "complete", None))
        or getattr(result, "truncated", None) is True
        or getattr(result, "partial", None) is True
        or bool(getattr(result, "errors", None))
        or action_ok is False or verified is False
        or _explicit_false(getattr(
            getattr(result, "action_result", None),
            "verified", None))
        or status_text in _FAILED_STATUSES
        or (bool(status_text) and status_text not in (
            "done", "completed", "complete", "success", "ok")))
    ok = handled is True and error is None and not failed_shape
    mode = getattr(result, "mode", None)
    mode = getattr(mode, "value", mode)
    complexity = strict_int(getattr(result, "complexity", None),
                            lo=0, hi=3)
    if complexity is None:
        # Enum complexity (IntEnum) is a real int subclass;
        # anything else unknown is 0, never int(nan) crash.
        raw = getattr(result, "complexity", None)
        complexity = strict_int(
            getattr(raw, "value", None), lo=0, hi=3) or 0
    return {"ok": ok,
            "text": redact_text_bounded(result.response,
                                        limit=20000),
            "error": error, "mode": clean_str(
                mode, limit=64, default="jarvis") or "jarvis",
            "complexity": complexity,
            "handled": handled is True,
            "verified": verified,
            "status": "done" if ok else
            status_text if status_text
            and status_text not in ("done", "completed",
                                    "complete", "success",
                                    "ok") else "failed"}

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

from types import SimpleNamespace
from typing import Any, Dict, Optional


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

    # -- recall -------------------------------------------------
    def get_context(self, query: str) -> _Context:
        lines = []
        memory = getattr(self.panel, "memory", None)
        if memory is not None and query:
            for hit in memory.search(query, limit=8):
                lines.append(f"- {hit.get('text', '')}")
        brain = getattr(self.panel, "memory_brain", None)
        if brain is not None and query:
            try:
                recalled = brain.recall(query, limit=8)
                for item in recalled.get("items", []):
                    text = item.get("text") or item.get("content") \
                        or ""
                    if text:
                        lines.append(f"- {text}")
            except Exception:
                pass  # recall is advisory, never fatal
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
            f"User: {user_text}\nAssistant: {assistant_response}",
            kind="turn", source="legacy-api")

    def record_episode(self, episode: Any = None, **kw) -> None:
        data = episode if isinstance(episode, dict) else kw
        memory = getattr(self.panel, "memory", None)
        if memory is None:
            return
        goal = data.get("goal", "")
        summary = data.get("summary", "")
        memory.add_event(f"Goal: {goal}\nOutcome: {summary}",
                         kind="task", source="kernel")

    add_episode = record_episode

    def remember_fact(self, content: str,
                      category: str = "general") -> Optional[str]:
        memory = getattr(self.panel, "memory", None)
        if memory is None:
            raise RuntimeError("profile memory not available")
        # Raises ValueError on secret-bearing text.
        return memory.add_fact(
            content, source=f"legacy-api:{category}")

    # -- retrieval-router tier adapters ---------------------------
    # build_retrieval_router registers <tier>._store.retrieve;
    # these adapters expose the profile store through that seam
    # so kernel retrieval reads the singular memory, not a
    # second FridayMemory.
    def _tier_store(self, kind):
        panel_memory = getattr(self.panel, "memory", None)
        class _Store:
            def retrieve(self, query, top_k=5):
                from friday.memory.interfaces import (
                    MemoryEntry, MemoryTier)
                tier = {"event": MemoryTier.EPISODIC,
                        "fact": MemoryTier.SEMANTIC,
                        "preference": MemoryTier.PROCEDURAL}[kind]
                if panel_memory is None:
                    return []
                return [
                    MemoryEntry(content=h.get("text", ""),
                                tier=tier,
                                entry_id=str(h.get("id", "")),
                                metadata={"store": "profile"})
                    for h in panel_memory.search(query, limit=top_k)
                    if h.get("kind") == kind]
        return SimpleNamespace(_store=_Store())

    @property
    def episodic(self):
        return self._tier_store("event")

    @property
    def semantic(self):
        return self._tier_store("fact")

    @property
    def procedural(self):
        return self._tier_store("preference")

    # -- status ---------------------------------------------------
    @property
    def working(self):
        panel = self.panel
        active = None
        for task in getattr(panel, "tasks", {}).values():
            if getattr(task, "status", "") in (
                    "running", "queued", "waiting_approval"):
                active = SimpleNamespace(
                    text=getattr(task, "goal", ""),
                    steps_total=0, steps_completed=0,
                    status=getattr(task, "status", ""))
                break
        if active is None and self._active_goal:
            active = SimpleNamespace(
                text=self._active_goal, steps_total=0,
                steps_completed=0, status="running")
        return SimpleNamespace(active_goal=active)

    def set_active_goal(self, goal: str) -> None:
        self._active_goal = goal

    def complete_goal(self) -> None:
        self._active_goal = None

    def get_statistics(self) -> Dict[str, Any]:
        stats: Dict[str, Any] = {"store": "profile"}
        memory = getattr(self.panel, "memory", None)
        if memory is not None:
            try:
                stats["profile"] = memory.counts()
            except Exception as exc:
                stats["profile_error"] = str(exc)
        brain = getattr(self.panel, "memory_brain", None)
        if brain is not None:
            try:
                stats["brain"] = brain.counts()
            except Exception as exc:
                stats["brain_error"] = str(exc)
        return stats


def legacy_command_refusal(ctx, text: str):
    """Kill/pause/secret refusal for the compatibility bridge
    lane. The singular conversation lane applies its own
    governance (control intents like reset-kill stay usable),
    so this is only for bridge-only wiring."""
    panel = getattr(ctx, "panel", None)
    kill = getattr(panel, "kill", None)
    if kill is not None and getattr(kill, "tripped", False):
        return ("kill switch is tripped; legacy command lane "
                "refused (reset it in the panel/conversation)")
    daemon = getattr(panel, "daemon", None)
    if getattr(panel, "paused", False) or (
            daemon is not None and getattr(daemon, "paused", False)):
        return "JARVIS is paused; legacy command lane refused"
    from friday.secrets_text import contains_secret
    if contains_secret(text or ""):
        return ("secret value in command text; refused and not "
                "sent to a model/operator (use credential broker)")
    return None


def execute_text(ctx, text: str, *, wake_word=None,
                 metadata=None, session: str = "legacy-api") -> dict:
    """Execute one command synchronously (call in a threadpool).

    Returns a normalized dict for CommandResponse / WS payloads.
    """
    text = (text or "").strip()
    if not text:
        return {"ok": False, "text": "", "error": "empty command",
                "mode": "jarvis", "complexity": 0, "handled": False,
                "verified": None}
    from friday.secrets_text import contains_secret
    if contains_secret(text):
        refusal = ("secret value in command text; refused and "
                   "not sent to a model/operator (use credential "
                   "broker)")
        return {"ok": False, "text": refusal, "error": refusal,
                "mode": "jarvis", "complexity": 0, "handled": True,
                "verified": None, "status": "refused"}

    panel = getattr(ctx, "panel", None)
    if getattr(ctx, "panel_injected", False) and panel is not None \
            and getattr(panel, "conversation", None) is not None:
        result = panel.conversation.handle(
            text, session=session, source="legacy-api")
        answer = result.get("answer", "") or ""
        status = result.get("status", "")
        refused = status in ("error", "killed", "refused",
                             "paused", "denied")
        return {
            "ok": not refused,
            "text": answer,
            "error": answer if refused else None,
            "mode": result.get("mode", "jarvis"),
            "complexity": 0 if result.get("path") == "answer"
            else 2,
            "handled": True,
            "verified": None,
            "intent": result.get("intent", ""),
            "status": status,
            "task": result.get("task"),
        }

    if not getattr(ctx, "bridge", None):
        return {"ok": False, "text": "",
                "error": "Bridge not initialized",
                "mode": "jarvis", "complexity": 0,
                "handled": False, "verified": None}
    refusal = legacy_command_refusal(ctx, text)
    if refusal:
        return {"ok": False, "text": refusal, "error": refusal,
                "mode": "jarvis", "complexity": 0, "handled": True,
                "verified": None, "status": "refused"}
    result = ctx.bridge.process(command=text, wake_word=wake_word,
                                context=metadata)
    verified = None
    if getattr(result, "action_result", None) is not None:
        verified = getattr(result.action_result, "verified", None)
    return {"ok": True, "text": result.response, "error": None,
            "mode": result.mode.value,
            "complexity": int(result.complexity),
            "handled": bool(result.handled),
            "verified": verified, "status": "done"}

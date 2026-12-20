"""Planner for novel goals: fast path and routines first, model last.

Order of thought, cheapest first:
1. Fast path -- everyday commands, deterministic, microseconds.
2. Learned routine -- muscle memory from a past success.
3. Model decomposition -- only for genuinely novel goals, routed
   by privacy class, output validated step by step before anything
   touches the laptop.
4. Honest failure -- no model configured means JARVIS says so
   instead of hallucinating a plan.

Steps are human-operator steps (open/click/type/... in real Chrome
or apps). No service connectors anywhere in the plan.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from friday.brain.providers import PrivacyClass, PrivacyRouter, classify_privacy
from friday.human.executor import ACTIONS
from friday.human.routines import RoutineStep, RoutineStore
from friday.models.router import ModelCapability
from friday.profile.fastpath import FastPathRouter

_FAST_STEPS = {
    "open_gmail": ("email", [RoutineStep(
        "open", "https://mail.google.com", expect="Inbox")]),
    "open_maps": ("browser", [RoutineStep(
        "open", "https://maps.google.com", expect="Maps")]),
    "open_youtube": ("browser", [RoutineStep(
        "open", "https://www.youtube.com", expect="YouTube")]),
}

_TOGGLE_HINTS = (
    ("email", ("gmail", "email", "inbox", "mail")),
    ("messaging", ("whatsapp", "message", "telegram", "dm ")),
    ("shopping_payments", ("buy", "order", "pay", "shop", "cart")),
    ("coding", ("code", "script", "program", "bug", "github")),
    ("files", ("file", "folder", "download", "document", "organise",
               "organize")),
)


def infer_toggle(goal: str) -> str:
    text = goal.lower()
    # Negated actions are prohibitions, not the task surface:
    # "compare deadlines, do not email anyone" is browser work,
    # not email work. Strip negated clauses before hint matching.
    text = re.sub(
        r"\b(?:do not|don't|dont|never|no|not|without)\b[^.,;]*",
        " ", text)
    for toggle, hints in _TOGGLE_HINTS:
        if any(re.search(r"(?<![a-z])" + re.escape(h.strip())
                         + r"(?![a-z])", text) for h in hints):
            return toggle
    return "browser"


@dataclass
class Plan:
    goal: str
    toggle: str
    steps: List[RoutineStep] = field(default_factory=list)
    source: str = "model"     # fastpath|routine|model|heuristic|none
    privacy: PrivacyClass = PrivacyClass.PERSONAL
    rationale: str = ""
    needs_model: bool = False

    def to_dict(self) -> dict:
        return {"goal": self.goal, "toggle": self.toggle,
                "steps": [s.to_dict() for s in self.steps],
                "source": self.source, "privacy": self.privacy.value,
                "rationale": self.rationale,
                "needs_model": self.needs_model}


class GoalPlanner:
    def __init__(self, *, fastpath: Optional[FastPathRouter] = None,
                 routines: Optional[RoutineStore] = None,
                 privacy_router: Optional[PrivacyRouter] = None) -> None:
        self.fastpath = fastpath or FastPathRouter()
        self.routines = routines
        self.privacy_router = privacy_router

    async def plan(self, goal: str, *,
                   observation_summary: str = "",
                   memory_context: str = "") -> Plan:
        privacy = classify_privacy(goal)
        toggle = infer_toggle(goal)

        fast = self.fastpath.route(goal)
        if fast.handled:
            steps = self._fast_steps(fast.routine, fast.args)
            if steps:
                return Plan(goal, toggle, steps, "fastpath", privacy,
                            f"everyday command: {fast.routine}")

        if self.routines is not None:
            routine = self.routines.get(goal)
            if routine is not None:
                return Plan(goal, routine.toggle, list(routine.steps),
                            "routine", privacy,
                            f"learned routine, {routine.successes} "
                            "past successes")

        heuristic = self._heuristic(goal, toggle, privacy)
        if heuristic is not None:
            return heuristic

        if self.privacy_router is None:
            return Plan(goal, toggle, [], "none", privacy,
                        "novel goal and no model provider configured "
                        "yet; add one in onboarding", needs_model=True)

        prompt = self._prompt(goal, observation_summary, memory_context)
        try:
            response = await self.privacy_router.complete(
            prompt, privacy=privacy,
            capability=ModelCapability.REASONING,
            system_prompt="You plan laptop tasks as a human would do "
                          "them in a browser or app. Reply with JSON "
                          "only.")
        except Exception as exc:
            return Plan(goal, toggle, [], "none", privacy,
                        f"no eligible model provider: {exc}",
                        needs_model=True)
        steps, rationale = self._parse(response.text)
        if not steps:
            return Plan(goal, toggle, [], "none", privacy,
                        "model returned no usable steps; not acting "
                        "on a guess", needs_model=True)
        return Plan(goal, toggle, steps, "model", privacy, rationale)

    def plan_sync(self, goal: str, **kwargs: Any) -> Plan:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.plan(goal, **kwargs))
        box: Dict[str, Any] = {}

        def run() -> None:
            try:
                box["value"] = asyncio.run(self.plan(goal, **kwargs))
            except BaseException as exc:
                box["error"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join()
        if "error" in box:
            raise box["error"]
        return box["value"]

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _fast_steps(routine: str, args: Dict[str, Any]
                    ) -> List[RoutineStep]:
        if routine in _FAST_STEPS:
            return list(_FAST_STEPS[routine][1])
        if routine == "web_search" and args.get("query"):
            return [RoutineStep(
                "open",
                "https://www.google.com/search?q="
                + quote_plus(str(args["query"])),
                expect=str(args["query"]).split()[0])]
        if routine == "open_app" and args.get("app"):
            app = str(args["app"]).strip()
            # "open example.com" is a site visit, not an app launch.
            if " " not in app and "." in app:
                return [RoutineStep("open", "https://" + app),
                        RoutineStep("read")]
            return [RoutineStep("open", app)]
        return []

    @staticmethod
    def _heuristic(goal: str, toggle: str,
                   privacy: PrivacyClass) -> Optional[Plan]:
        text = goal.strip()
        m = re.search(r"(https?://\S+|[\w-]+\.(?:com|in|org|net|io|dev)"
                      r"(?:/\S*)?)", text.lower())
        if m and any(w in text.lower()
                     for w in ("open", "go to", "visit", "check")):
            url = m.group(1)
            if not url.startswith("http"):
                url = "https://" + url
            return Plan(goal, toggle,
                        [RoutineStep("open", url),
                         RoutineStep("read")],
                        "heuristic", privacy, "direct site visit")
        return None

    @staticmethod
    def _prompt(goal: str, observation: str, memory: str) -> str:
        return (
            f"Goal: {goal}\n"
            f"Current screen: {observation or 'unknown'}\n"
            f"Relevant memory: {memory or 'none'}\n\n"
            "Decompose into human-operator steps in the real browser "
            "or app, like a person would. No APIs or connectors.\n"
            f"Allowed actions: {', '.join(ACTIONS)}.\n"
            "Reply JSON only: {\"rationale\": \"...\", \"steps\": "
            "[{\"action\": \"open\", \"target\": \"https://...\", "
            "\"text\": \"\", \"expect\": \"text that proves it worked\"}]}"
            "\nKeep steps minimal, each with an expect where possible. "
            "Never include passwords or secrets in steps. "
            "Never invent a URL or domain: if the exact official "
            "site is not known from the goal, memory, or screen, "
            "the first step must open a Google search for it. "
            "Respect every prohibition in the goal (for example "
            "'do not email' or 'do not pay') as a hard constraint.")

    @staticmethod
    def _parse(text: str) -> tuple:
        match = re.search(r"\{.*\}", text or "", re.DOTALL)
        if not match:
            return [], ""
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return [], ""
        steps: List[RoutineStep] = []
        for raw in data.get("steps", [])[:30]:
            if not isinstance(raw, dict):
                continue
            action = str(raw.get("action", "")).lower()
            if action not in ACTIONS:
                continue    # invalid step never reaches the laptop
            target = str(raw.get("target", ""))[:500]
            text = str(raw.get("text", ""))[:2000]
            if re.match(r"(?i)\s*(javascript|data|file|vbscript):",
                        target):
                continue    # dangerous scheme never reaches laptop
            from friday.secrets_text import contains_secret
            if contains_secret(text) or contains_secret(target):
                continue    # model-invented secrets never typed
            steps.append(RoutineStep(
                action=action,
                target=target, text=text,
                expect=str(raw.get("expect", ""))[:200]))
        return steps, str(data.get("rationale", ""))[:500]

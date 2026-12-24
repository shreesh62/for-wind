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
import math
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
from friday.exc_note import exc_note


def _canon(value) -> str:
    """Canonical verdict/key spelling: fullwidth, zero-width,
    camelCase and separator variants are one identity."""
    if not isinstance(value, str):
        return ""
    import re as _re
    import unicodedata as _ud
    text = "".join(ch for ch in _ud.normalize("NFKC", value)
                   if _ud.category(ch) != "Cf")
    text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return _re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _claim_ok(value) -> bool:
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1) or _canon(value) in (
                                 "true", "yes", "on", "1", "ok",
                                 "success", "done", "verified",
                                 "completed", "passed", "finished",
                                 "complete")


def _flag_set(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, int) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return _canon(value) not in (
            "", "false", "no", "off", "0", "none", "error_free",
            "no_error", "not_failed", "failure_free")
    return True


_FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "denied", "killed",
    "cancelled", "canceled", "partial", "incomplete", "unknown",
    "timeout", "timed_out", "refused", "landed_unknown",
    "needs_approval", "queued", "blocked", "paused",
    "human_lane", "waiting", "not_completed", "not_done",
    "pending", "running", "skipped", "unverified",
    "not_started", "in_progress", "needs_choice", "incomplete",
    "needs_choice", "awaiting_approval", "approval_needed"})


def _record_failure(record) -> bool:
    """Explicit failure evidence in a verdict record, under any
    canonical key/status spelling. Benign error_free/error_code=0
    and author/verification_status fields stay clean."""
    if not isinstance(record, dict):
        return True
    for key, value in list(record.items())[:256]:
        name = _canon(key)
        if name in ("error", "errors", "failed", "is_failed", "has_failed",
                    "truncated", "is_truncated", "landed_unknown",
                    "needs_approval", "refusal", "refused",
                    "blocked", "cancelled", "canceled"):
            if _flag_set(value):
                return True
        elif name in ("error_code", "status_code", "http_status",
                      "code"):
            if isinstance(value, bool) or value is None:
                if value is not None:
                    return True
            elif isinstance(value, (int, float)):
                if value not in (0, 200, 201, 202, 204) and not (
                        name == "code" and value == 0):
                    # error_code=0 is benign; a bare code is only
                    # failure evidence when it is an HTTP error.
                    if name != "code" or value >= 400:
                        return True
            elif _canon(value) not in ("", "0", "ok", "success",
                                       "none", "error_free"):
                return True
        elif name == "status":
            if value is not None and not isinstance(value, str):
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    if value >= 400:
                        return True
                else:
                    return True
            elif _canon(value) in _FAILURE_STATUSES:
                return True
        elif name in ("ok", "success", "done", "verified",
                      "completed", "passed", "finished",
                      "complete", "is_done", "is_complete",
                      "is_success", "succeeded"):
            if not _claim_ok(value):
                return True
        elif name in ("finish_reason", "finishreason"):
            if _canon(value) in ("length", "content_filter",
                                 "error", "max_tokens", "refusal",
                                 "incomplete", "failed"):
                return True
    return False

def _is_finite_number(value) -> bool:
    """math.isfinite that survives huge ints (10**400 raises
    OverflowError in float conversion, crashing the caller)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


_TOGGLE_HINTS = (
    ("email", ("gmail", "email", "inbox", "mail")),
    ("messaging", ("whatsapp", "message", "telegram", "dm ")),
    ("shopping_payments", ("buy", "order", "pay", "shop", "cart")),
    ("coding", ("code", "script", "program", "bug", "github",
                "terminal")),
    ("files", ("file", "folder", "download", "document", "organise",
               "organize", "notepad", "save as", "explorer")),
    ("system_control", ("spotify", "calculator", "paint",
                        "volume", "brightness", "settings", "music",
                        "screenshot", "lock", "brave", "chrome",
                        "pause music", "next track", "next song",
                        "media", "app")),
)


_TOGGLE_RANK_EARLY = {"shopping_payments": 6, "messaging": 5,
                      "email": 5, "files": 4, "coding": 3,
                      "system_control": 2, "browser": 1}


def infer_toggle(goal: str) -> str:
    from friday.planner._constraints import positive_text
    # Negated actions are prohibitions, not the task surface:
    # "compare deadlines, do not email anyone" is browser work,
    # not email work. Strip negated clauses before hint matching
    # (clause-aware: "no-code tool to email" keeps its email, and
    # "do not email or pay" drops both). A compound goal is gated
    # by its highest-risk surface, not whichever hint came first:
    # "buy the gift and email the receipt" is shopping work.
    text = positive_text(
        goal[:8000] if isinstance(goal, str) else "").lower()
    best = "browser"
    for toggle, hints in _TOGGLE_HINTS:
        if any(re.search(r"(?<![a-z])" + re.escape(h.strip())
                         + r"(?![a-z])", text) for h in hints):
            if _TOGGLE_RANK_EARLY.get(toggle, 0) > \
                    _TOGGLE_RANK_EARLY.get(best, 0):
                best = toggle
    return best


@dataclass
class Plan:
    goal: str
    toggle: str
    steps: List[RoutineStep] = field(default_factory=list)
    source: str = "model"     # fastpath|routine|model|heuristic|none
    privacy: PrivacyClass = PrivacyClass.PERSONAL
    rationale: str = ""
    needs_model: bool = False

    def __post_init__(self):
        self.goal = self.goal[:4000] if isinstance(
            self.goal, str) else ""
        known_toggles = {"browser", "email", "messaging",
                         "shopping_payments", "coding", "files",
                         "system_control"}
        self.toggle = _canon(self.toggle) \
            if _canon(self.toggle) in known_toggles else "browser"
        if not isinstance(self.steps, list):
            self.steps = []
        if len(self.steps) > 64:
            # A partial plan executed as the whole plan is a
            # fabricated completion; refuse and ask the model.
            self.steps = []
            self.needs_model = True
        else:
            self.steps = [st for st in self.steps
                          if callable(getattr(st, "to_dict", None))]
        self.source = self.source[:64] if isinstance(
            self.source, str) and self.source else "none"
        if isinstance(self.privacy, str) and not isinstance(
                self.privacy, PrivacyClass):
            try:
                self.privacy = PrivacyClass(_canon(self.privacy))
            except ValueError:
                self.privacy = PrivacyClass.PERSONAL
        elif not isinstance(self.privacy, PrivacyClass):
            self.privacy = PrivacyClass.PERSONAL
        self.rationale = self.rationale[:1000] if isinstance(
            self.rationale, str) else ""
        self.needs_model = self.needs_model is True

    def __repr__(self) -> str:
        return (f"Plan(toggle={self.toggle!r}, "
                f"steps={len(self.steps) if isinstance(self.steps, list) else 0}, "
                f"source={self.source if self.source in ('fastpath', 'routine', 'model', 'heuristic', 'none') else 'none'!r}, "
                f"privacy={self.privacy!r}, "
                f"needs_model={self.needs_model is True!r})")

    def to_dict(self) -> dict:
        from friday.secrets_text import redact as _redact
        from friday.secrets_text import redact_obj as _redact_obj
        # Re-sanitise at serialisation: fields mutated after
        # construction must not leak step secrets or crash.
        steps = []
        raw_steps = self.steps if isinstance(self.steps, list) else []
        # Mutated oversized/invalid step lists are not a
        # partial plan to present as complete.
        steps_invalid = len(raw_steps) > 64
        for step in raw_steps[:64]:
            try:
                row = step.to_dict()
            except Exception:
                steps_invalid = True
                continue
            if isinstance(row, dict):
                steps.append(_redact_obj(row))
            else:
                steps_invalid = True
        if steps_invalid:
            steps = []
        privacy = self.privacy
        if isinstance(privacy, str) and not isinstance(
                privacy, PrivacyClass):
            try:
                privacy = PrivacyClass(_canon(privacy))
            except ValueError:
                privacy = PrivacyClass.PERSONAL
        elif not isinstance(privacy, PrivacyClass):
            privacy = PrivacyClass.PERSONAL
        return {"goal": _redact(self.goal[:20000])[:4000]
                if isinstance(self.goal, str) else "",
                "toggle": self.toggle if self.toggle in (
                    "browser", "email", "messaging",
                    "shopping_payments", "coding", "files",
                    "system_control") else "browser",
                "steps": steps,
                "source": self.source[:64]
                if isinstance(self.source, str) and self.source
                else "none",
                "privacy": privacy.value,
                "rationale": _redact(self.rationale[:20000])[:1000]
                if isinstance(self.rationale, str) else "",
                "needs_model": self.needs_model is True
                or steps_invalid}


class GoalPlanner:
    def __init__(self, *, fastpath: Optional[FastPathRouter] = None,
                 routines: Optional[RoutineStore] = None,
                 privacy_router: Optional[PrivacyRouter] = None,
                 preferred_apps=None) -> None:
        self.fastpath = fastpath or FastPathRouter()
        self.routines = routines
        self.privacy_router = privacy_router
        # Profile preferred apps by role (apps.file_manager...);
        # panel refreshes this when settings change.
        self.preferred_apps = {
            str(k)[:64]: v[:256] for k, v in
            list(preferred_apps.items())[:32]
            if isinstance(v, str)} \
            if isinstance(preferred_apps, dict) else {}

    async def plan(self, goal: str, *,
                   observation_summary: str = "",
                   memory_context: str = "") -> Plan:
        from friday.planner._constraints import bounded_goal
        goal = bounded_goal(goal, 4000)
        observation_summary = bounded_goal(observation_summary, 4000)
        memory_context = bounded_goal(memory_context, 4000)
        privacy = classify_privacy(goal)
        # The model prompt also carries observation + memory;
        # sensitivity is the max over everything sent. A
        # public-classified goal with memory/screen attached
        # must not send that context to a training provider.
        if privacy is PrivacyClass.PUBLIC and (
                observation_summary.strip()
                or memory_context.strip()):
            # Screen/memory context is the user's own data by
            # construction; a content classifier missing it must
            # not downgrade the route to a training provider.
            privacy = PrivacyClass.PERSONAL
        toggle = infer_toggle(goal)
        if not goal.strip():
            return Plan(goal, toggle, [], "none", privacy,
                        "empty goal; nothing to plan",
                        needs_model=False)

        fast = self.fastpath.route(goal)
        if getattr(fast, "handled", None) is True:
            mapped = self._fast_steps(fast.routine, fast.args)
            if mapped and mapped[1]:
                fast_toggle, steps = mapped
                return Plan(goal, fast_toggle, steps, "fastpath",
                            privacy,
                            f"everyday command: {fast.routine}")

        if self.routines is not None:
            routine = self.routines.get(goal)
            routine_steps = getattr(routine, "steps", None)
            if routine is not None and isinstance(
                    routine_steps, list) and routine_steps:
                successes = routine.successes if isinstance(
                    getattr(routine, "successes", None), int) \
                    and not isinstance(routine.successes, bool) \
                    and routine.successes >= 0 else 0
                return Plan(goal, routine.toggle,
                            list(routine_steps),
                            "routine", privacy,
                            f"learned routine, {successes} "
                            "past successes")

        heuristic = self._heuristic(goal, toggle, privacy)
        if heuristic is not None:
            return heuristic

        # Basic desktop/media/app routines next: commands the
        # clause grammar does not parse (open downloads folder,
        # calculator arithmetic, show desktop, now playing) must
        # still never depend on a model returning steps (empty
        # plan = "no routine, steps or planner" and nothing
        # happened on the laptop). The clause grammar above owns
        # the broader compound shapes and its step vocabulary
        # (volume level targets, Spotify ctrl+k search, Notepad
        # write+save); the panel command path runs these desktop
        # routines directly for the basic shapes.
        from friday.human.desktop_routines import \
            match_desktop_command
        desktop = match_desktop_command(
            goal, preferred_apps=self.preferred_apps)
        if desktop is not None and getattr(desktop, "steps", None):
            return Plan(goal, desktop.toggle,
                        list(desktop.steps),
                        "fastpath", privacy,
                        f"deterministic routine: {desktop.routine}")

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
                        f"no eligible model provider: {exc_note(exc)}",
                        needs_model=True)
        steps, rationale = self._parse(
            response.text if isinstance(
                getattr(response, "text", None), str) else "")
        if not steps:
            return Plan(goal, toggle, [], "none", privacy,
                        "model returned no usable steps; not acting "
                        "on a guess", needs_model=True)
        # A model plan that does what the goal prohibits is not a
        # plan to trim and run partially (dropping the send click
        # could still leave a composed draft one click from sent);
        # reject it whole and say so.
        from friday.planner._constraints import (
            categories_in, prohibited_categories)
        prohibited = prohibited_categories(goal)
        if prohibited:
            for step in steps:
                hit = prohibited & categories_in(
                    f"{step.action} {step.target} {step.text}")
                if hit:
                    return Plan(
                        goal, toggle, [], "none", privacy,
                        "model plan violated the goal's prohibition "
                        f"({', '.join(sorted(hit))}); not acting on it",
                        needs_model=True)
        # Gate by the surface the steps actually touch, not only
        # the surface the goal wording hinted at: a "book a flight"
        # goal whose steps click Pay is shopping/payments work and
        # must pass that toggle/approval gate.
        step_toggle = _steps_toggle(steps)
        if _TOGGLE_RANK_EARLY.get(step_toggle, 0) > \
                _TOGGLE_RANK_EARLY.get(toggle, 0):
            toggle = step_toggle
        return Plan(goal, toggle, steps, "model", privacy, rationale)

    def plan_sync(self, goal: str, *, timeout_s: float = 180.0,
                  **kwargs: Any) -> Plan:
        if isinstance(timeout_s, bool) or not isinstance(
                timeout_s, (int, float)) or not _is_finite_number(timeout_s) or float(timeout_s) <= 0:
            timeout_s = 180.0
        timeout_s = max(1.0, min(float(timeout_s), 600.0))
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            async def _bounded():
                return await asyncio.wait_for(
                    self.plan(goal, **kwargs), timeout=timeout_s)
            return asyncio.run(_bounded())
        box: Dict[str, Any] = {}

        def run() -> None:
            try:
                box["value"] = asyncio.run(self.plan(goal, **kwargs))
            except BaseException as exc:
                box["error"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=timeout_s)
        if thread.is_alive():
            raise TimeoutError(
                "goal planning did not finish in time; not acting "
                "on a partial plan")
        if "error" in box:
            raise box["error"]
        return box["value"]

    # -- internals ---------------------------------------------------------
    def _fast_steps(self, routine: str, args: Dict[str, Any]):
        """(toggle, steps) for a fast routine, or None to fall
        through to heuristic/model planning. steps_for owns both
        vocabularies: desktop-routine steps for basic app/media/
        volume commands and launch-id steps for spoken app names
        (settings pages, WhatsApp, VS Code...)."""
        from friday.human.fast_steps import steps_for
        return steps_for(routine, args,
                         preferred_apps=self.preferred_apps)

    def heuristic_plan(self, goal: str) -> Optional[Plan]:
        """Deterministic grammar only; never calls a model. Used
        by the panel to infer the governing toggle before
        submission as well as by plan() itself. The broader
        clause grammar (multi-app, Brave/YouTube/Chrome/
        Instagram/WhatsApp/Gmail, Notepad write+save) wins over
        the basic desktop routines, which remain the fallback
        for shapes it does not parse (folder opens, calculator
        arithmetic, window controls, now-playing)."""
        if not isinstance(goal, str) or not goal.strip() \
                or len(goal) > 4000:
            return None
        plan = self._heuristic(goal, infer_toggle(goal),
                               classify_privacy(goal))
        if plan is not None and plan.steps:
            return plan
        from friday.human.desktop_routines import \
            match_desktop_command
        desktop = match_desktop_command(
            goal, preferred_apps=self.preferred_apps)
        if desktop is not None and getattr(desktop, "steps", None):
            return Plan(goal, desktop.toggle,
                        list(desktop.steps), "heuristic",
                        classify_privacy(goal),
                        f"deterministic routine: {desktop.routine}")
        return plan

    def _heuristic(self, goal: str, toggle: str,
                   privacy: PrivacyClass) -> Optional[Plan]:
        """Deterministic grammar for everyday desktop/browser work.

        This is the layer whose absence caused the text20 smoke
        failure: basic commands (open several apps, pause music,
        set volume, write+save a note) fell through to a model
        route that was ineligible on the PC, produced an empty
        plan, and the operator then reported "no routine, steps
        or planner for goal" without touching the desktop. A
        human does not need a model to open Calculator; neither
        does JARVIS. Anything this grammar cannot parse whole
        returns None and the model/honest-empty-plan path decides
        -- a partial plan for half a compound goal is never
        executed as if it were the whole goal.
        """
        text = " ".join(str(goal or "").strip().split())
        text = re.sub(r"^(?:hey\s+)?jarvis[, ]+", "", text,
                      flags=re.IGNORECASE)
        if not text:
            return None
        planned = _plan_goal(text, preferred_apps=self.preferred_apps)
        if planned is None:
            # Direct site visit (pre-existing heuristic). A negated
            # visit ("do not open example.com, tell me about it")
            # is a question about the site, never a visit.
            from friday.planner._constraints import (
                prohibited_categories)
            if "open" in prohibited_categories(text):
                return None
            m = re.search(
                r"(https?://\S+|[\w-]+\.(?:com|in|org|net|io|dev)"
                r"(?:/\S*)?)", text.lower())
            if m and any(w in text.lower() for w in
                         ("open", "go to", "visit", "check")):
                url = m.group(1)
                from friday.secrets_text import contains_secret
                if "@" in url.split("/")[2] if "://" in url else \
                        contains_secret(url):
                    return None
                if not url.startswith("http"):
                    url = "https://" + url
                return Plan(goal, "browser",
                            [RoutineStep("open", url),
                             RoutineStep("read")],
                            "heuristic", privacy, "direct site visit")
            return None
        plan_toggle, steps, rationale = planned
        if not steps or len(steps) > 64:
            return None
        for step in steps:
            target = getattr(step, "target", "")
            if isinstance(target, str) and not target.lower(
                    ).startswith(("http://", "https://")) \
                    and target.lower().split(
                    "?")[0].endswith(tuple(
                        e for e in _EXECUTABLE_EXTS
                        if e != ".com")) and \
                    getattr(step, "action", "") in (
                        "open", "write_file", "close_reopen_file"):
                return None
        return Plan(goal, plan_toggle, steps, "heuristic", privacy,
                    rationale)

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
            "'do not email' or 'do not pay') as a hard constraint. "
            "Media steps use target pause/play/next/previous; "
            "volume/brightness targets are levels from 0 to 1; "
            "key targets are chords like ctrl+s or enter; open "
            "targets are URLs, single-token app ids (calc, "
            "mspaint, explorer, notepad, spotify, brave) or local "
            "document paths, never multi-word app names.")

    @staticmethod
    def _parse(text: str) -> tuple:
        """Validate model steps before anything touches the laptop.

        Malformed containers, non-string fields, dangerous open
        targets, submit-key smuggling in typed text, unbounded
        waits/levels, and duplicate consequential clicks are all
        dropped; a plan with nothing usable left is empty, which
        the caller reports honestly instead of acting on a guess.
        """
        from friday.planner._constraints import as_finite_float, as_text
        from friday.secrets_text import contains_secret, redact
        if not isinstance(text, str) or len(text) > 200_000:
            return [], ""
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return [], ""
        def _no_dupes(pairs):
            obj = {}
            for k, v in pairs:
                if k in obj:
                    raise ValueError("duplicate plan key")
                obj[k] = v
            return obj
        try:
            data = json.loads(match.group(0),
                              object_pairs_hook=_no_dupes)
        except ValueError:
            return [], ""
        if not isinstance(data, dict):
            return [], ""
        raw_steps = next(
            (v for k, v in data.items()
             if _canon(k) == "steps"), [])
        if not isinstance(raw_steps, list):
            return [], ""
        if len(raw_steps) > 30:
            # Truncating would execute a partial plan as if
            # it were the whole goal.
            return [], ""
        steps: List[RoutineStep] = []
        seen_consequential = set()
        for raw in raw_steps:
            if not isinstance(raw, dict):
                continue
            raw = {_canon(k): v for k, v in raw.items()
                   if isinstance(k, str)}
            action = as_text(raw.get("action", ""), 40)
            if action is None or _canon(action) not in ACTIONS:
                continue    # invalid step never reaches the laptop
            action = _canon(action)
            target = as_text(raw.get("target", ""), 500)
            text_val = as_text(raw.get("text", ""), 2000)
            expect = as_text(raw.get("expect", ""), 200)
            if target is None or text_val is None or expect is None:
                continue
            if contains_secret(text_val) or contains_secret(target):
                continue    # model-invented secrets never typed
            if contains_secret(expect):
                expect = ""
            if action == "open" and not _safe_open_target(target):
                continue
            if action == "type" and ("\n" in text_val
                                     or "\r" in text_val
                                     or "\t" in text_val):
                # A raw newline/tab in typed text is a submit key:
                # it can send a half-composed message. The model
                # must use an explicit key step, which the gates see.
                continue
            if action == "key" and not _safe_key_target(target):
                continue
            if action == "wait":
                secs = as_finite_float(target)
                if secs is None or secs < 0 or secs > 30:
                    continue
                target = str(secs)
            if action in ("volume", "brightness"):
                if target.lower() not in ("mute", "unmute", "up",
                                           "down"):
                    level = as_finite_float(target)
                    if level is None or not 0.0 <= level <= 1.0:
                        continue
                    target = str(level)
            if action == "media" and target.lower() not in (
                    "pause", "play", "next", "previous",
                    "spotify_search_play"):
                continue
            if action in ("click", "open", "key"):
                from friday.planner._constraints import categories_in
                if categories_in(target) or (
                        action == "key"
                        and target.strip().lower() == "enter"):
                    key = (action, target.strip().lower(),
                           text_val.strip().lower())
                    if key in seen_consequential:
                        continue  # never double-send/pay/delete
                    seen_consequential.add(key)
            steps.append(RoutineStep(
                action=action, target=target, text=text_val,
                expect=expect))
        rationale = as_text(next(
            (v for k, v in data.items()
             if _canon(k) == "rationale"), ""), 500) or ""
        return steps, redact(rationale)



_EXECUTABLE_EXTS = (".exe", ".bat", ".cmd", ".ps1", ".msi", ".scr",
                    ".vbs", ".js", ".jar", ".com", ".pif", ".hta",
                    ".lnk", ".reg", ".dll")


def _safe_open_target(target: str) -> bool:
    """Open targets are http(s) URLs, single-token app ids, or local
    document paths -- never another scheme, an executable, a UNC
    share, or a multi-word command line the model invented."""
    t = target.strip()
    if not t:
        return False
    # Browsers strip tabs/newlines inside schemes ("java\tscript:");
    # judge the target the way the browser would see it.
    squashed = re.sub(r"[\x00-\x20]+", "", t).lower()
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):", squashed)
    if scheme and scheme.group(1) not in ("http", "https"):
        # A Windows drive path (C:\...) is not a scheme.
        if not re.match(r"^[a-z]:[\\/]", squashed):
            return False
    if scheme and scheme.group(1) in ("http", "https") \
            and "://" not in squashed:
        return False  # https:host bypassed authority checks
    if t.startswith("\\\\"):
        return False  # UNC share
    if "://" in t:
        authority = t.split("://", 1)[1].split("/")[0]
        if "@" in authority:
            return False  # embedded credentials
        from urllib.parse import unquote as _unquote
        host = _unquote(authority).lower().rstrip(".")
        if host.startswith("["):
            host = host[1:].split("]")[0]
        else:
            host = host.split(":")[0]
        if host in ("169.254.169.254", "metadata.google.internal",
                    "localhost") or host.endswith(".localhost"):
            return False
        # Model-invented open targets never point at loopback/
        # private/link-local services (local admin panels,
        # router pages, cloud metadata by another spelling).
        import ipaddress as _ip
        try:
            addr = _ip.ip_address(host)
        except ValueError:
            addr = None
        if addr is not None and (
                addr.is_loopback or addr.is_private
                or addr.is_link_local or addr.is_reserved
                or addr.is_multicast or addr.is_unspecified):
            return False
        # Integer/octal/hex IPv4 spellings browsers resolve
        # (2130706433, 0177.0.0.1, 0x7f000001) are loopback too.
        _parts = host.split(".")
        def _num(s):
            try:
                return int(s, 16) if s.startswith("0x") else \
                    int(s, 8) if len(s) > 1 and s.startswith("0") \
                    and s.isdigit() else int(s) if s.isdigit() else None
            except ValueError:
                return None
        _nums = [_num(x) for x in _parts]
        if _nums and all(n is not None for n in _nums):
            if len(_nums) == 1 and _nums[0] <= 0xFFFFFFFF:
                _a = _ip.ip_address(_nums[0])
                if _a.is_loopback or _a.is_private or _a.is_link_local \
                        or _a.is_reserved or _a.is_multicast \
                        or _a.is_unspecified:
                    return False
            elif 2 <= len(_nums) <= 4:
                # inet_aton forms browsers resolve: leading
                # parts are single bytes, the last part fills
                # the remaining bytes (127.1, 0x7f.1, 10.1).
                _head, _last = _nums[:-1], _nums[-1]
                _last_max = (1 << (8 * (5 - len(_nums)))) - 1
                if any(not 0 <= n <= 255 for n in _head) \
                        or not 0 <= _last <= _last_max:
                    return False
                _value = 0
                for _n in _head:
                    _value = (_value << 8) | _n
                _value = (_value << (8 * (5 - len(_nums)))) | _last
                _a = _ip.ip_address(_value)
                if _a.is_loopback or _a.is_private or _a.is_link_local \
                        or _a.is_reserved or _a.is_multicast \
                        or _a.is_unspecified:
                    return False
    path_part = t.split("?")[0].split("#")[0].lower()
    if not path_part.startswith(("http://", "https://")):
        # ".com" is also a domain suffix: only a path-like target
        # ending in it is an executable, "example.com" is a site.
        exts = _EXECUTABLE_EXTS if ("/" in path_part
                                    or "\\" in path_part) else \
            tuple(e for e in _EXECUTABLE_EXTS if e != ".com")
        _clean_path = path_part.rstrip(". ").split(":", 1)[0] \
            if ":$" in path_part else path_part.rstrip(". ")
        if _clean_path.endswith(exts):
            return False
    if " " in t and not re.match(r"^(?:[A-Za-z]:\\|~[/\\]|/)", t):
        return False  # multi-word app names / command lines
    if any(ch in t for ch in ("&", "|", ";", "`", "$(")):
        return False
    if "/" not in t and "\\" not in t and "." not in t:
        # Single-token app ids are a small operator vocabulary,
        # not any shell binary the model can name.
        return t.lower() in {
            "calc", "calculator", "mspaint", "paint", "explorer",
            "notepad", "spotify", "brave", "chrome", "code",
            "word", "excel", "powerpoint", "outlook", "teams",
            "slack", "discord", "telegram", "whatsapp",
            "settings", "camera", "photos", "terminal"}
    return True


_SAFE_KEYS = {
    "enter", "escape", "esc", "space", "home", "end", "pageup",
    "pagedown", "up", "down", "left", "right", "f5",
    "ctrl+s", "ctrl+c", "ctrl+v", "ctrl+a", "ctrl+f", "ctrl+t",
    "ctrl+w", "ctrl+l", "ctrl+k", "ctrl+n", "ctrl+z", "ctrl+y",
    "ctrl+shift+tab", "ctrl+tab", "alt+f4", "alt+left", "alt+right",
}


def _safe_key_target(target: str) -> bool:
    """Model key steps are a small operator vocabulary. win+r,
    ctrl+shift+esc and friends are a shell escape hatch, not a
    planning step."""
    return _canon(target).replace("_", "+") in _SAFE_KEYS \
        or target.strip().lower() in _SAFE_KEYS


def _steps_toggle(steps) -> str:
    """Highest-risk toggle surface a step list actually touches."""
    from friday.planner._constraints import categories_in
    best = "browser"
    cat_toggle = {"payment": "shopping_payments",
                  "communicate": "email", "delete": "files",
                  "file": "files", "post": "messaging",
                  "call": "messaging"}
    for step in steps:
        for cat in categories_in(f"{step.target} {step.text}"):
            toggle = cat_toggle.get(cat)
            if toggle and _TOGGLE_RANK_EARLY.get(toggle, 0) > \
                    _TOGGLE_RANK_EARLY.get(best, 0):
                best = toggle
    return best


# ---------------------------------------------------------------------------
# Deterministic goal grammar (see GoalPlanner._heuristic).
# Each helper returns (toggle, steps, rationale) or None. Steps use
# only operator actions; "media"/"volume"/"brightness" are OS-level
# actions the desktop surface implements with read-back evidence.
# ---------------------------------------------------------------------------

_PATH_RE = re.compile(
    r"([A-Za-z]:\\[^\s,;]+(?: [^\s,;]+)*?|~[/\\][^\s,;]+|"
    r"/[^\s,;]+\.[A-Za-z0-9]{1,8})\s*$")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s,;]+(?: [^\s,;]+)*")

_SITES = {
    "gmail": ("email", "https://mail.google.com", "Inbox",
              "https://mail.google.com/mail/u/0/#search/{q}"),
    "youtube": ("browser", "https://www.youtube.com", "YouTube",
                "https://www.youtube.com/results?search_query={q}"),
    "instagram": ("browser", "https://www.instagram.com",
                  "Instagram", None),
    "google maps": ("browser", "https://maps.google.com", "Maps",
                    "https://maps.google.com/maps/search/{q}"),
    "maps": ("browser", "https://maps.google.com", "Maps",
             "https://maps.google.com/maps/search/{q}"),
    "github": ("coding", "https://github.com", "GitHub",
               "https://github.com/search?q={q}"),
    "linkedin": ("browser", "https://www.linkedin.com", "LinkedIn",
                 None),
    "reddit": ("browser", "https://www.reddit.com", "Reddit",
               "https://www.reddit.com/search/?q={q}"),
    "whatsapp web": ("messaging", "https://web.whatsapp.com",
                     "WhatsApp", None),
}

_TOGGLE_RANK = {"shopping_payments": 6, "messaging": 5, "email": 5,
                "files": 4, "coding": 3, "system_control": 2,
                "browser": 1}


def _clean_clause(text: str) -> str:
    text = " ".join(str(text or "").strip().split())
    text = re.sub(r"^(?:please|jarvis)[, ]+", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:please|for me)\s*$", "", text,
                  flags=re.IGNORECASE)
    return text.strip(" .!?,;")


def _basename(path: str) -> str:
    return re.split(r"[/\\]", path.strip())[-1]


_PATH_EXTS = (
    "txt", "md", "markdown", "log", "csv", "tsv", "json", "ini",
    "cfg", "py", "js", "ts", "html", "css", "xml", "yaml", "yml",
    "toml", "rst", "docx", "xlsx", "pptx", "pdf", "png", "jpg",
    "jpeg", "gif", "mp3", "wav", "mp4", "mov", "zip",
)
_TRAILING_CLAUSE = re.compile(
    r"\s+(?:so(?:\s+that)?\b.*|please\b.*|for\s+me\b.*|"
    r"and\s+(?:then\s+)?.*|then\b.*|"
    r"in\s+(?:notepad|word|explorer|file\s+explorer)\b.*|"
    r"to\s+(?:see|view|check|read|show|edit)\b.*)$",
    flags=re.IGNORECASE)


def _extract_path(text: str) -> str:
    """The real local path inside a sentence, or "".

    "C:\\Users\\Me\\Documents\\note.txt so I can see it" is the
    path plus a purpose clause, not an app named that whole
    string (text20 T10 reopen failure).  A known file extension
    ends the path; otherwise trailing purpose/conjunction
    clauses are trimmed.  Quoted paths pass through whole, and
    paths containing spaces survive either way."""
    raw = str(text or "").strip()
    quoted = re.search(
        r"[\"']([A-Za-z]:\\[^\"']+|~[/\\][^\"']+|/[^\"']+)[\"']",
        raw)
    if quoted:
        return quoted.group(1).strip()
    m = re.search(r"([A-Za-z]:\\.*|~[/\\].*|/\S.*)$", raw)
    if not m:
        return ""
    candidate = m.group(1).strip()
    ext = re.match(
        r"^(.+?\.(?:%s))(?=\s|$|[.,;:!?])"
        % "|".join(_PATH_EXTS), candidate, flags=re.IGNORECASE)
    if ext:
        return ext.group(1).strip()
    previous = None
    while previous != candidate:
        previous = candidate
        candidate = _TRAILING_CLAUSE.sub("", candidate).strip()
    return candidate.strip(" \'\".")


def _wait(seconds: float) -> RoutineStep:
    return RoutineStep("wait", str(seconds))


def _open_app_steps(name: str, preferred_apps=None,
                    argument: str = ""):
    from friday.human.fast_steps import canonical_app
    # The profile's preferred file manager replaces the generic
    # file-manager/Explorer name (the user's choice, never
    # hardcoded): the clause grammar used to plan Explorer
    # while the desktop matcher planned the preferred app, so
    # compound file goals opened the wrong manager (fix87).
    _generic_fm = " ".join(str(name or "").lower().split()) in (
        "file manager", "my file manager", "explorer",
        "file explorer", "windows explorer")
    if _generic_fm and isinstance(preferred_apps, dict):
        _pref = preferred_apps.get("file_manager") or \
            preferred_apps.get("apps.file_manager") or ""
        if isinstance(_pref, str) and _pref.strip():
            resolved = canonical_app(_pref.strip())
            if resolved is not None:
                launch, expect, toggle = resolved
                return toggle, [RoutineStep(
                    "open", launch, text=argument, expect=expect)]
    resolved = canonical_app(name)
    if resolved is None:
        return None
    launch, expect, toggle = resolved
    return toggle, [RoutineStep("open", launch, text=argument,
                                expect=expect)]


def _navigate_steps(vehicle, url: str, expect: str = ""):
    """Steps that show ``url`` in the named browser vehicle.

    A bare URL open goes to the OS default browser, which is
    the wrong vehicle when the user named Brave/Chrome (and
    the wrong Chrome profile when one was named).  With a
    vehicle, navigation is GUI work in that browser: open it
    (with its profile argument) if needed, then address-bar
    navigate.  Without a vehicle the historic bare URL open
    stands."""
    if not vehicle:
        return [RoutineStep("open", url, expect=expect)]
    steps: List[RoutineStep] = []
    if not vehicle.get("opened"):
        steps.append(RoutineStep(
            "open", vehicle["app"],
            text=vehicle.get("profile_arg", ""),
            expect=vehicle.get("expect", "")))
        steps.append(_wait(0.8))
        vehicle["opened"] = True
    steps += [RoutineStep("key", "ctrl+l"), _wait(0.3),
              RoutineStep("type", "", text=url),
              RoutineStep("key", "enter", expect=expect),
              _wait(0.8)]
    return steps


def _vehicle_url_steps(vehicle, planned):
    """Rewrite a planned (toggle, steps) whose step is a bare
    URL open into vehicle navigation, preserving the rest."""
    if not vehicle or planned is None:
        return planned
    toggle, steps = planned[0], list(planned[1])
    out: List[RoutineStep] = []
    for step in steps:
        if step.action == "open" and str(
                step.target).startswith(("http://", "https://")):
            out += _navigate_steps(vehicle, step.target,
                                   step.expect)
        else:
            out.append(step)
    return toggle, out


def _site_steps(name: str, query: str = ""):
    site = _SITES.get(" ".join(name.lower().split()))
    if site is None:
        return None
    toggle, url, expect, search_url = site
    if query and search_url:
        url = search_url.format(q=quote_plus(query))
        expect = query.split()[0]
    elif query:
        return None
    return toggle, [RoutineStep("open", url, expect=expect)]


def _type_steps(content: str) -> List[RoutineStep]:
    """Type multi-line text as segmented type/Enter steps: a raw
    newline inside one type step is a submit key and is refused
    by the operator, by design."""
    steps: List[RoutineStep] = []
    lines = str(content).split("\n")
    if len(lines) > 100:
        # Whole-or-nothing: typing the first 100 lines of a
        # longer dictation silently truncates user content.
        return []
    for i, line in enumerate(lines):
        if i:
            steps.append(RoutineStep("key", "enter"))
        if line:
            steps.append(RoutineStep("type", "", text=line))
    return steps


def _save_steps(path: str) -> List[RoutineStep]:
    return [RoutineStep("key", "ctrl+s"), _wait(0.6),
            RoutineStep("key", "ctrl+a"),
            RoutineStep("type", "", text=path,
                        expect=_basename(path)),
            RoutineStep("key", "enter", expect=_basename(path)),
            _wait(0.6),
            # Overwrite confirmation only appears when the file
            # already exists; optional so a fresh save is not
            # failed by its absence.
            RoutineStep("click", "Yes", expect=_basename(path),
                        optional=True),
            _wait(0.4)]


def _extract_lines(content: str) -> Optional[str]:
    """'first line X and second line Y' -> 'X\\nY'; quoted or plain
    text passes through. Returns None for an empty dictation."""
    content = content.strip(" \'\"")
    m = re.match(
        r"(?:these\s+)?(?:two|2)\s+lines?\s*(?:exactly)?\s*:\s*"
        r"first\s+line\s+(.+?)\s+and\s+second\s+line\s+(.+)$",
        content, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip() + "\n" + m.group(2).strip()
    m = re.match(r"first\s+line\s+(.+?)\s+and\s+second\s+line\s+(.+)$",
                 content, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip() + "\n" + m.group(2).strip()
    content = re.sub(r"^exactly\s*:\s*", "", content,
                     flags=re.IGNORECASE)
    # "write <token> in it" -- the pronoun names the editor,
    # it is not dictated content.
    content = re.sub(
        r"\s+(?:in|into)\s+(?:it|the\s+file|notepad|there)$",
        "", content, flags=re.IGNORECASE)
    return content or None


def _write_file_step(path: str, content: str) -> RoutineStep:
    return RoutineStep("write_file", path, text=content,
                       expect=_basename(path))


def _is_text_path(path: str) -> bool:
    ext = path.rsplit(".", 1)[-1].lower() if "." in _basename(path) \
        else ""
    return ext in ("", "txt", "md", "markdown", "log", "csv",
                   "tsv", "json", "ini", "cfg", "py", "js", "ts",
                   "html", "css", "xml", "yaml", "yml", "toml",
                   "rst")


def _plan_write_save(text: str):
    """Open an editor, write dictated content, save to a path --
    and the close/reopen and create-file variants of the same
    human routine. Parsed whole, before clause splitting, because
    the dictated content itself contains 'and'.

    When the content and a text-file path are both known, the
    plan is one deterministic ``write_file`` step (create parent
    folder, write exact lines, read back, open in Notepad and
    prove the window).  The GUI type-then-Save-As sequence it
    replaces stalled on the missing-folder dialog on the text20
    PC and never created the file.  GUI steps remain only where
    the content is not known up front (save-as of an already-open
    document) or the target is a rich-text format."""
    low = text.lower()
    # Close and reopen a file: actually close the file's tab
    # first, then reopen the exact path and verify the new tab
    # (smoke T10: merely re-opening an already-open file is
    # unattributable and a stale cannot-find modal can sit over
    # it).  The path is extracted from the sentence, so a
    # trailing purpose clause ("... so I can see it") is never
    # part of it.
    m = re.search(
        r"\b(?:reopen|open)\s+(?:it|the\s+file|that\s+file|"
        r"this\s+file)\s+(?:again\s+)?(?:from\s+|at\s+)?(.+)$",
        text, flags=re.IGNORECASE) or re.search(
        r"\breopen\s+(?:the\s+file\s+|that\s+file\s+)?(.+)$",
        text, flags=re.IGNORECASE)
    if m:
        path = _extract_path(m.group(1))
        if path:
            return ("files",
                    [RoutineStep("close_reopen_file", path,
                                 expect=_basename(path))],
                    "close and reopen saved file")
    # Create a file at a path with given text.
    m = re.match(
        r"create\s+(?:a\s+)?(?:new\s+)?(?:text\s+)?file\s+(?:at\s+)?"
        r"(.+?)\s+(?:with|containing)\s+(?:the\s+text\s+)?(.+)$",
        text, flags=re.IGNORECASE)
    if m and ("\\" in m.group(1) or "/" in m.group(1)):
        path = _extract_path(m.group(1)) or \
            m.group(1).strip(" \'\"")
        content = _extract_lines(m.group(2))
        if content:
            if _is_text_path(path):
                return ("files", [_write_file_step(path, content)],
                        "create file with dictated text")
            return ("files",
                    [RoutineStep("open", "notepad", expect="Notepad"),
                     _wait(0.8), RoutineStep("key", "ctrl+n"),
                     _wait(0.4)] + _type_steps(content)
                    + _save_steps(path),
                    "create file with dictated text")
    # Open editor and write [content] [, then] save as path.
    m = re.match(
        r"(?:open|launch)\s+(notepad|word|microsoft\s+word)"
        r"\s*(?:,|and)\s+(?:write|type)\s+(.+)$", text,
        flags=re.IGNORECASE)
    if m:
        editor, rest = m.group(1), m.group(2)
        path = ""
        save = re.search(
            r",?\s*(?:and\s+)?(?:then\s+)?save\s+(?:the\s+file\s+|it\s+)?"
            r"as\s+(.+)$", rest, flags=re.IGNORECASE)
        if save:
            path = _extract_path(save.group(1)) or \
                save.group(1).strip(" \'\".")
            rest = rest[:save.start()].rstrip(" ,")
        content = _extract_lines(rest)
        if not content:
            return None
        if path and _is_text_path(path):
            return ("files", [_write_file_step(path, content)],
                    "editor write/save routine")
        opened = _open_app_steps(editor)
        if opened is None:
            return None
        steps = list(opened[1]) + [_wait(0.8),
                                   RoutineStep("key", "ctrl+n"),
                                   _wait(0.4)] + _type_steps(content)
        if path:
            steps += _save_steps(path)
        return "files", steps, "editor write/save routine"
    # Write/type content and save as path (editor already open).
    m = re.match(r"(?:write|type)\s+(.+?)\s*,?\s*(?:then\s+)?save\s+"
                 r"(?:the\s+file\s+|it\s+)?as\s+(.+)$", text,
                 flags=re.IGNORECASE)
    if m:
        content = _extract_lines(m.group(1))
        path = _extract_path(m.group(2)) or \
            m.group(2).strip(" \'\".")
        if content:
            if _is_text_path(path):
                return ("files",
                        [_write_file_step(path, content)],
                        "write and save dictated text")
            return ("files", _type_steps(content) + _save_steps(path),
                    "write and save in focused editor")
    if "save" in low and " as " in low:
        m = re.match(r"save\s+(?:the\s+file\s+|it\s+|this\s+)?as\s+(.+)$",
                     text, flags=re.IGNORECASE)
        if m:
            path = _extract_path(m.group(1)) or \
                m.group(1).strip(" \'\".")
            return ("files", _save_steps(path),
                    "save focused file as path")
    return None


def _plan_play(text: str):
    """Play a named track/video in a named app (GUI search, like a
    human; no service connector)."""
    m = re.match(r"(?:open|launch)\s+(spotify|youtube)\s+and\s+play\s+(.+)$",
                 text, flags=re.IGNORECASE) or re.match(
        r"play\s+(.+?)\s+(?:on|in)\s+(spotify|youtube)$", text,
        flags=re.IGNORECASE)
    if not m:
        return None
    if m.re.pattern.startswith("play"):
        query, app = m.group(1), m.group(2)
    else:
        app, query = m.group(1), m.group(2)
    query = _clean_clause(query)
    if not query:
        return None
    if app.lower() == "spotify":
        # One media step, not raw Ctrl+K/type/Enter keys:
        # Enter blindly plays the top quick-search result
        # (a slowed cover / tribute version can rank first)
        # and a first-title-word window check then claims
        # success.  The surface step ranks exact title+artist
        # candidates, rejects unrequested versions, retries
        # the next candidate on a GSMTC mismatch, and only
        # reports success when GSMTC title AND artist match.
        # The query keeps its "<title> by <artist>" boundary.
        title = re.split(r"\s+by\s+", query,
                         flags=re.IGNORECASE)[0].strip()
        return ("system_control", [
            RoutineStep("open", "spotify", expect="Spotify"),
            RoutineStep("media", "spotify_search_play",
                        text=query, expect=title),
        ], "Spotify GUI search-and-play routine")
    site = _site_steps("youtube", query)
    if site is None:
        return None
    toggle, steps = site
    steps += [_wait(1.0),
              RoutineStep("click", query, expect="YouTube")]
    return toggle, steps, "YouTube search-and-open routine"


def _plan_open_list(text: str, preferred_apps=None, vehicle=None):
    """Open one or several apps/sites/files in one command."""
    m = re.match(r"(?:open|launch|start)\s+(.+)$", text,
                 flags=re.IGNORECASE)
    if not m:
        return None
    rest = _clean_clause(m.group(1))
    if rest.lower() in ("it", "that", "this", "them"):
        # A pronoun is a referent, never an app named "it"
        # (fix87: "find the file ... and open it" planned an
        # app launch for "it").
        return None
    # "open chrome with my profile 1": the explicit profile
    # travels as the validated launch argument; dropping it
    # operated whatever profile was default (fix87).
    _prof = re.search(
        r"^(?:google\s+)?chrome\b[^,;]*?\bprofile\s+"
        r"(\d{1,3})\s*$", rest, flags=re.IGNORECASE)
    if _prof:
        return ("browser", [RoutineStep(
            "open", "chrome",
            text=f"--profile-directory=Profile "
                 f"{int(_prof.group(1))}",
            expect="Chrome")], "open chrome profile routine")
    rest = re.sub(r"\s+with\s+(?:my\s+)?.*profile.*$", "", rest,
                  flags=re.IGNORECASE)
    # A path (possibly with spaces) is one target, not a list.
    # Extract it from the sentence: "open C:\...\note.txt so I
    # can see it" opens the file, not an app named the whole
    # remainder (text20 T10).
    if re.match(r"[A-Za-z]:\\", rest) or rest.startswith(("~", "/")) \
            or re.match(r"(?:the\s+file|that\s+file)\s+"
                        r"(?:[A-Za-z]:\\|~[/\\]|/)", rest,
                        flags=re.IGNORECASE):
        path = _extract_path(rest)
        if path:
            return ("files",
                    [RoutineStep("open", path,
                                 expect=_basename(path))],
                    "open local path")
    # "open the file <path> in notepad" / "open <path> in <app>"
    in_app = re.match(r"(?:the\s+file\s+)?(.+?)\s+in\s+"
                      r"(notepad|word|explorer|file\s+explorer)$",
                      rest, flags=re.IGNORECASE)
    if in_app and ("\\" in in_app.group(1)
                   or "/" in in_app.group(1)):
        path = _extract_path(in_app.group(1)) or \
            in_app.group(1).strip(" \'\"")
        return ("files",
                [RoutineStep("open", path, expect=_basename(path)),
                 _wait(0.6)], "open file in its editor")
    items = [item.strip() for item in
             re.split(r",|\s+and\s+", rest) if item.strip()]
    if not items or len(items) > 6:
        return None
    steps: List[RoutineStep] = []
    toggles = []
    for item in items:
        item = _clean_clause(item)
        # "instagram reels" / "my instagram messages" are site
        # areas, with or without a possessive.
        area = re.match(
            r"(?:my\s+|the\s+)?(instagram)\s+"
            r"(reels|messages|direct|inbox)$",
            item, flags=re.IGNORECASE)
        if area:
            path = ("reels/" if area.group(2).lower() == "reels"
                    else "direct/inbox/")
            steps += _navigate_steps(
                vehicle,
                "https://www.instagram.com/" + path, "Instagram")
            toggles.append("browser")
            continue
        planned = _site_steps(
            re.sub(r"^(?:my|the)\s+", "", item,
                   flags=re.IGNORECASE)) or _open_app_steps(
            item, preferred_apps=preferred_apps)
        planned = _vehicle_url_steps(vehicle, planned)
        if planned is None:
            return None
        toggles.append(planned[0])
        steps += planned[1]
        steps.append(_wait(0.15))
    if steps and steps[-1].action == "wait":
        steps.pop()
    toggle = max(toggles, key=lambda t: _TOGGLE_RANK.get(t, 0))
    return toggle, steps, "open app/site list routine"


def _calculator_steps(expr: str, expected: str):
    return [RoutineStep("open", "calc", expect="Calculator"),
            _wait(0.8),
            # Clear any stale entry/result first: the display
            # after Enter is this calculation, not a leftover.
            RoutineStep("key", "escape"),
            RoutineStep("type", "", text=expr),
            RoutineStep("key", "enter", expect=expected),
            _wait(0.4)]


def _plan_calculator(text: str):
    """Open Calculator and work out verbal/symbolic arithmetic
    in the GUI, with the expected result as step evidence."""
    from friday.human.arithmetic import verbal_arithmetic
    m = re.match(
        r"(?:open|launch)\s+(?:the\s+)?calculator\s*(?:,|and)\s+"
        r"(?:then\s+)?(?:work\s+out|calculate|compute|type|"
        r"what\s+is|solve)\s+(.+)$", text, flags=re.IGNORECASE) \
        or re.match(
        r"(?:work\s+out|calculate|compute|solve)\s+(.+?)"
        r"(?:\s+in\s+(?:the\s+)?calculator)?$", text,
        flags=re.IGNORECASE)
    if not m:
        return None
    converted = verbal_arithmetic(m.group(1))
    if converted is None:
        return None
    expr, expected = converted
    return ("system_control", _calculator_steps(expr, expected),
            "calculator arithmetic routine")


def _terminal_content(raw: str) -> str:
    """Dictated file content: 'the words X and the number Y',
    quoted text, or plain text."""
    raw = _clean_clause(raw)
    m = re.match(
        r"(?:the\s+)?words?\s+(.+?)\s+and\s+(?:the\s+)?"
        r"number\s+(.+)$", raw, flags=re.IGNORECASE)
    if m:
        return f"{m.group(1).strip()} {m.group(2).strip()}"
    m = re.match(r"(?:the\s+)?(?:words?|number|text)\s+(.+)$",
                 raw, flags=re.IGNORECASE)
    if m:
        raw = m.group(1).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    return raw.strip()


def _plan_terminal(text: str):
    """Open a terminal and run a Python command that writes
    dictated content to a named file, then read it back in the
    same terminal so success is visible, not claimed.

    Only the generated write/read commands are planned here;
    arbitrary dictated shell is not assembled from prose."""
    m = re.match(
        r"(?:open|launch)\s+(?:a\s+|the\s+)?"
        r"(terminal|windows\s+terminal|powershell|"
        r"command\s+prompt|cmd)\s*(?:,|and)\s+(?:then\s+)?"
        r"run\s+(?:a\s+)?python\s+command\s+"
        r"(?:that\s+|to\s+)?writes?\s+(.+?)\s+"
        r"(?:into|to|in)\s+(?:the\s+file\s+)?(.+)$",
        text, flags=re.IGNORECASE)
    if not m:
        return None
    shell = "cmd" if m.group(1).lower() in (
        "command prompt", "cmd") else "powershell"
    content = _terminal_content(m.group(2))
    path = _extract_path(m.group(3)) or \
        m.group(3).strip(" \'\".")
    if not content or not path or len(content) > 500 \
            or len(path) > 500 or "\n" in content \
            or "\n" in path or not _is_text_path(path):
        return None
    import json as _json
    if shell == "powershell":
        # Single-quoted PowerShell argument; inner strings are
        # JSON-escaped Python literals, single quotes folded to
        # a unicode escape so they cannot break out.
        def q(value):
            return _json.dumps(value).replace("'", "\\u0027")
        write = ("python -c 'import pathlib; "
                 f"p=pathlib.Path({q(path)}); "
                 "p.parent.mkdir(parents=True, exist_ok=True); "
                 f"p.write_text({q(content)}, "
                 "encoding=\"utf-8\")'")
        read = ("python -c 'import pathlib; "
                f"print(pathlib.Path({q(path)}).read_text("
                "encoding=\"utf-8\"))'")
        opened = _open_app_steps("powershell")
    else:
        def q(value):
            return "'" + value.replace("\\", "\\\\").replace(
                "'", "\\'") + "'"
        write = ('python -c "import pathlib; '
                 f"p=pathlib.Path({q(path)}); "
                 "p.parent.mkdir(parents=True, exist_ok=True); "
                 f"p.write_text({q(content)}, "
                 "encoding='utf-8')\"")
        read = ('python -c "import pathlib; '
                f"print(pathlib.Path({q(path)}).read_text("
                "encoding='utf-8'))\"")
        opened = _open_app_steps("cmd")
    if opened is None:
        return None
    steps = list(opened[1]) + [
        _wait(1.0),
        RoutineStep("type", "", text=write),
        RoutineStep("key", "enter"),
        _wait(1.0),
        RoutineStep("type", "", text=read),
        RoutineStep("key", "enter", expect=content[:60]),
        _wait(0.6)]
    return ("coding", steps,
            "terminal python write-file routine")


_ORDINALS = ("first", "second", "third", "fourth", "fifth",
             "sixth", "seventh", "eighth", "ninth", "tenth")


def _plan_first_results(clause: str):
    """Open the first N search results in separate tabs, one by
    one, waiting between tabs.  Each result opens from a fresh
    duplicate of the search tab, so the search tab itself stays
    put as the return point for the next result."""
    m = re.match(
        r"open\s+the\s+first\s+"
        r"(\d+|two|three|four|five|six|seven|eight|nine|ten)"
        r"\s+(results?|links?|items?)\s+in\s+"
        r"(?:separate|new|different)\s+tabs?"
        r"(?:\s+one\s+by\s+one)?"
        r"(?:,?\s+waiting\s+"
        r"(\d+(?:\.\d+)?|one|two|three|four|five|ten|fifteen|"
        r"thirty)\s+seconds?\s+between\s+each\s+tab)?$",
        clause, flags=re.IGNORECASE)
    if not m:
        return None
    words = {"two": 2, "three": 3, "four": 4, "five": 5,
             "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "one": 1, "fifteen": 15, "thirty": 30}
    count = words.get(m.group(1).lower())
    if count is None:
        count = int(m.group(1))
    if not 2 <= count <= len(_ORDINALS):
        return None
    wait_s = 1.0
    if m.group(3):
        wait_s = float(words.get(m.group(3).lower())
                       or m.group(3))
    wait_s = max(0.0, min(30.0, wait_s))
    noun = m.group(2).lower().rstrip("s")
    steps: List[RoutineStep] = []
    for i in range(count):
        steps += [RoutineStep("key", "ctrl+l"), _wait(0.3),
                  RoutineStep("key", "alt+enter"), _wait(0.8),
                  RoutineStep("click",
                              f"{_ORDINALS[i]} {noun}"),
                  _wait(0.8)]
        if i < count - 1:
            if wait_s:
                steps.append(_wait(wait_s))
            # Back to the search tab (the duplicate was
            # inserted right after it).
            steps += [RoutineStep("key", "ctrl+shift+tab"),
                      _wait(0.4)]
    return ("browser", steps,
            "open first results in tabs routine")


def _plan_clause(text: str, context: str = "", vehicle=None,
                 preferred_apps=None, last_query: str = ""):
    """One clause of a goal. ``context`` is the app/site named by a
    previous clause ("open gmail, search for X")."""
    clause = _clean_clause(text)
    low = clause.lower()
    if not clause:
        return None
    # Negated clauses are prohibitions, never actions. The caller
    # drops them; a lone negated goal plans nothing here.
    if re.match(r"(?:do\s+not|don\'t|dont|never|mat)\b", low):
        return ("browser", [], "negated clause skipped")
    # -- fullscreen (ordinary GUI, never escalation) ---------------
    if re.match(r"(?:exit|leave|close)\s+(?:the\s+)?full\s?screen"
                r"(?:\s+mode)?$", low):
        return ("browser", [RoutineStep("key", "escape")],
                "exit fullscreen routine")
    if re.match(r"(?:make|put|set|switch|go|enter)?\s*"
                r"(?:the\s+|this\s+|it\s+)?"
                r"(?:video|photo|image|reel|player|window)?\s*"
                r"(?:to\s+)?full\s?screen(?:\s+mode)?"
                r"(?:\s+please)?$", low) and "full" in low:
        # The player's own fullscreen shortcut; the click-label
        # route needs controls that auto-hide.  Key evidence is
        # the sent key plus layout change, judged by the
        # operator like every other key step.
        return ("browser", [RoutineStep("key", "f")],
                "fullscreen routine")
    # -- seek --------------------------------------------------------
    _num_words = {"one": 1, "two": 2, "three": 3, "four": 4,
                  "five": 5, "six": 6, "seven": 7, "eight": 8,
                  "nine": 9, "ten": 10, "fifteen": 15,
                  "thirty": 30, "sixty": 60, "half": 30}
    m = re.match(
        r"seek\s+(?:to\s+)?(?:(\d{1,3})\s*:\s*(\d{1,2})|"
        r"(\d+|one|two|three|four|five|six|seven|eight|nine|"
        r"ten|fifteen|thirty|sixty)\s*"
        r"(minutes?|mins?|seconds?|secs?))$", low)
    if m:
        if m.group(1) is not None:
            secs = int(m.group(1)) * 60 + int(m.group(2))
        else:
            _n = _num_words.get(m.group(3))
            _n = int(m.group(3)) if _n is None else _n
            secs = _n * 60 if m.group(4).startswith("min") else _n
        if not 0 < secs <= 3600:
            return None
        return ("system_control",
                [RoutineStep("media", "seek_to", text=str(secs),
                             expect="position")],
                "seek to position routine")
    # -- compound brightness/volume levels ---------------------------
    # "set my brightness to 40 percent and the volume to 30
    # percent" / "set the volume back to 55 and brightness back
    # to 65": every level named in the clause, in order, when
    # the clause is only levels and connectors (fix87).
    _levels = list(re.finditer(
        r"(brightness|volume)\s+(?:back\s+)?(?:to\s+)?"
        r"(\d{1,3})\s*(?:percent|%)", low))
    if _levels:
        _rest = re.sub(
            r"(brightness|volume)\s+(?:back\s+)?(?:to\s+)?"
            r"\d{1,3}\s*(?:percent|%)", " ", low)
        _rest = re.sub(
            r"\b(?:set|my|the|and|then|back|to|please|player)\b",
            " ", _rest).strip(" ,;")
        if not _rest and all(
                int(m.group(2)) <= 100 for m in _levels):
            return ("system_control", [
                RoutineStep(m.group(1),
                            f"{int(m.group(2)) / 100.0:.2f}")
                for m in _levels],
                "set brightness/volume routine")
    # Player volume to about half / a level, same endpoint
    # semantics the desktop matcher already uses for app volume.
    m = re.match(
        r"(?:set\s+)?(?:the\s+)?(?:player\s+)?volume\s+"
        r"(?:back\s+)?to\s+(?:about\s+)?"
        r"(half|a\s+quarter|three\s+quarters?)$", low)
    if m:
        _frac = {"half": "0.50", "a quarter": "0.25"}.get(
            " ".join(m.group(1).split()), "0.75")
        return ("system_control",
                [RoutineStep("volume", _frac)],
                "set volume fraction routine")
    # -- read and report ----------------------------------------------
    # "tell me how many unread chats I have" / "tell me the
    # subject of the most recent result": the read step's text
    # is the answer; the prohibitions around it are constraints
    # the parser already recorded, never actions here.
    if re.match(r"(?:just\s+)?(?:tell\s+me|report|read\s+out|"
                r"check\s+and\s+tell\s+me)\b", low) and (
            context or re.search(
                r"\b(?:how many|who|what|subject|date|name|"
                r"count|unread|recent|latest|next|newest|"
                r"sender|title|status)\b", low)):
        _toggle = {"gmail": "email",
                   "whatsapp": "messaging"}.get(context, "browser")
        return (_toggle, [RoutineStep("read")],
                "read and report routine")
    # -- open the first N results in separate tabs ------------------
    planned = _plan_first_results(clause)
    if planned:
        return planned
    # -- open the first result/video ----------------------------------
    m = re.match(
        r"open\s+the\s+first\s+(result|video|link|item)"
        r"(\s+in\s+a\s+new\s+tab)?$", low)
    if m:
        _label = f"first {m.group(1)}"
        if m.group(2):
            # Duplicate the search tab (address-bar alt+enter),
            # open the result there, then the caller's switch-
            # back clause returns to the original search tab.
            return ("browser", [
                RoutineStep("key", "ctrl+l"), _wait(0.3),
                RoutineStep("key", "alt+enter"), _wait(0.8),
                RoutineStep("click", _label), _wait(0.8)],
                "open first result in new tab routine")
        return ("browser",
                [RoutineStep("click", _label), _wait(0.8)],
                "open first result routine")
    # -- find a named file, then open it ------------------------------
    m = re.match(
        r"find\s+(?:the\s+)?file\s+named\s+(.+)$", clause,
        flags=re.IGNORECASE)
    if m:
        _name = _clean_clause(m.group(1)).strip("\"'")
        if _name and "/" not in _name and "\\" not in _name:
            return ("files",
                    [RoutineStep("click", _name, expect=_name)],
                    "find named file routine")
        return None
    if low in ("open it", "open that", "open this"):
        # Referent of the previous find clause: Enter opens the
        # selected file.  Never an app launch for the pronoun.
        return ("files", [RoutineStep("key", "enter")],
                "open selected file routine")
    # -- media transport -------------------------------------------
    media = None
    if re.match(r"(?:pause|stop)(?:\s+(?:the|this|any|all))?\s*"
                r"(?:music|song|track|video|playback|reel|spotify|"
                r"episode|podcast|ad|advertisement|audio|media)"
                r"(?:\s+or\s+(?:music|video|audio|media))?"
                r"(?:\s+that(?:'s|\s+is)\s+playing)?$",
                low):
        media = "pause"
    elif re.match(r"(?:resume|continue|play)(?:\s+(?:the|this))?\s*"
                  r"(?:music|song|track|video|playback|it)"
                  r"(?:\s+again)?$", low) or low in (
            "play it again", "play again", "resume"):
        media = "play"
    elif re.match(r"(?:next|skip)(?:\s+(?:the|this))?\s*"
                  r"(?:track|song|video|reel)?(?:\s+please)?$", low):
        media = "next"
    elif re.match(r"(?:previous|prev|last)\s+(?:track|song)$", low):
        media = "previous"
    if media:
        return ("system_control",
                [RoutineStep("media", media)],
                "media transport routine")
    # -- volume / brightness ---------------------------------------
    m = re.match(r"(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+)?"
                 r"(\d{1,3})\s*(?:percent|%)?$", low) or re.match(
        r"set\s+(?:the\s+)?volume\s+to\s+(\d{1,3})\s*"
        r"(?:percent|%)$", low)
    if m:
        if int(m.group(1)) > 100:
            return None
        level = int(m.group(1)) / 100.0
        return ("system_control",
                [RoutineStep("volume", f"{level:.2f}")],
                "set endpoint volume routine")
    if low in ("mute", "mute the volume", "unmute",
               "unmute the volume", "volume up", "volume down",
               "increase the volume", "decrease the volume",
               "louder", "quieter"):
        target = ("mute" if "mute" in low and "unmute" not in low
                  else "unmute" if "unmute" in low
                  else "down" if low in ("volume down",
                                         "decrease the volume",
                                         "quieter") else "up")
        return ("system_control", [RoutineStep("volume", target)],
                "volume routine")
    m = re.match(r"(?:set\s+)?(?:the\s+)?brightness\s+(?:to\s+)?"
                 r"(\d{1,3})\s*(?:percent|%)?$", low)
    if m:
        if int(m.group(1)) > 100:
            return None
        level = int(m.group(1)) / 100.0
        return ("system_control",
                [RoutineStep("brightness", f"{level:.2f}")],
                "set display brightness routine")
    # -- search ------------------------------------------------------
    m = re.match(r"(?:in\s+(brave|chrome|google\s+chrome)\s*,?\s*)?"
                 r"(?:search|google)(?:\s+for)?\s+(.+)$", clause,
                 flags=re.IGNORECASE)
    if m:
        browser, query = m.group(1), _clean_clause(m.group(2))
        from friday.secrets_text import contains_secret
        if contains_secret(query):
            # A secret dictated into a search box leaves the laptop
            # for the search engine; never plan that.
            return None
        # "search youtube for X" / "search gmail for X"
        site_q = re.match(r"(youtube|gmail|github|reddit|maps)\s+"
                          r"for\s+(.+)$", query, flags=re.IGNORECASE)
        if site_q:
            planned = _vehicle_url_steps(
                vehicle, _site_steps(site_q.group(1),
                                     site_q.group(2)))
            if planned:
                return planned[0], planned[1], "site search routine"
        if context in _SITES:
            planned = _vehicle_url_steps(
                vehicle, _site_steps(context, query))
            if planned:
                return planned[0], planned[1], "site search routine"
        if vehicle:
            return ("browser", _navigate_steps(
                vehicle,
                "https://www.google.com/search?q="
                + quote_plus(query),
                query.split()[0]), "vehicle web search routine")
        if browser and browser.lower() == "brave":
            return ("browser", [
                RoutineStep("open", "brave", expect="Brave"),
                _wait(0.8), RoutineStep("key", "ctrl+t"),
                _wait(0.4), RoutineStep("type", "", text=query),
                RoutineStep("key", "enter",
                            expect=query.split()[0]),
            ], "Brave GUI search routine")
        return ("browser", [RoutineStep(
            "open",
            "https://www.google.com/search?q=" + quote_plus(query),
            expect=query.split()[0])], "web search routine")
    m = re.match(r"in\s+(brave|chrome)\s*,?\s*open\s+(.+)$", clause,
                 flags=re.IGNORECASE)
    if m:
        _veh = vehicle or {
            "app": m.group(1).lower(), "opened": False,
            "profile_arg": "",
            "expect": "Brave" if m.group(1).lower() == "brave"
            else "Chrome"}
        planned = _plan_open_list(
            "open " + m.group(2), preferred_apps=preferred_apps,
            vehicle=_veh)
        if planned:
            return planned
    # -- go to a site area / folder ---------------------------------
    m = re.match(r"(?:go\s+to|navigate\s+to)\s+(.+)$", clause,
                 flags=re.IGNORECASE)
    if m:
        area = _clean_clause(m.group(1)).lower()
        if context == "instagram" and area in (
                "reels", "messages", "direct", "inbox"):
            path = "reels/" if area == "reels" else "direct/inbox/"
            return ("browser", _navigate_steps(
                vehicle, "https://www.instagram.com/" + path,
                "Instagram"), "site area routine")
        if context == "gmail" and area in ("inbox", "sent",
                                           "drafts"):
            return ("email", _navigate_steps(
                vehicle,
                f"https://mail.google.com/mail/u/0/#{area}",
                "Inbox"), "site area routine")
        # "go to my Documents ProjectX folder": a known root
        # plus a subfolder, opened in the preferred file
        # manager with the folder as its argument.
        _folder = re.match(
            r"(?:my\s+|the\s+)?"
            r"(documents|downloads|desktop|pictures|music|videos)"
            r"(?:\s+([A-Za-z0-9][A-Za-z0-9 _.-]*?))?\s+folder$",
            _clean_clause(m.group(1)), flags=re.IGNORECASE)
        if _folder:
            _root = _folder.group(1).capitalize()
            _sub = (_folder.group(2) or "").strip()
            _path = f"~/{_root}" + (f"/{_sub}" if _sub else "")
            opened = _open_app_steps(
                "file manager", preferred_apps=preferred_apps,
                argument=_path)
            if opened:
                return (opened[0], list(opened[1]),
                        "open folder in file manager routine")
            return ("files", [RoutineStep(
                "open", _path, expect=_sub or _root)],
                "open folder routine")
        planned = _plan_open_list(
            "open " + m.group(1), preferred_apps=preferred_apps,
            vehicle=vehicle)
        if planned:
            return planned
    # -- type/write into the focused app ----------------------------
    m = re.match(r"(?:write|type)\s+(.+)$", clause,
                 flags=re.IGNORECASE)
    if m:
        content = _extract_lines(m.group(1))
        if content:
            return "files", _type_steps(content), "type routine"
    # -- save ---------------------------------------------------------
    planned = _plan_write_save(clause)
    if planned:
        return planned
    # -- close --------------------------------------------------------
    if re.match(r"close\s+(?:the\s+|this\s+)?"
                r"(?:window|file|app|application)$", low):
        return ("system_control", [RoutineStep("key", "alt+f4")],
                "close window routine")
    if re.match(r"close\s+(?:the\s+|this\s+)?tab$", low):
        return ("browser", [RoutineStep("key", "ctrl+w")],
                "close tab routine")
    m = re.match(r"close\s+(.+)$", clause, flags=re.IGNORECASE)
    if m:
        opened = _open_app_steps(
            _clean_clause(m.group(1)),
            preferred_apps=preferred_apps)
        if opened:
            return ("system_control",
                    list(opened[1]) + [_wait(0.5),
                                       RoutineStep("key", "alt+f4")],
                    "focus and close app routine")
    # -- scroll / tabs / keys / click --------------------------------
    if re.match(r"scroll\s+(?:down|to\s+the\s+next.*)$", low) or \
            low in ("next reel", "scroll to the next reel"):
        return ("browser", [RoutineStep("scroll", "down")],
                "scroll routine")
    if re.match(r"scroll\s+up$", low):
        return ("browser", [RoutineStep("scroll", "up")],
                "scroll routine")
    if low in ("new tab", "open a new tab", "open new tab"):
        # A named browser vehicle opens first: Ctrl+T typed
        # into whatever app happened to be foreground is not a
        # new browser tab (concurrent-task failure).
        if vehicle and not vehicle.get("opened"):
            vehicle["opened"] = True
            return ("browser", [
                RoutineStep("open", vehicle["app"],
                            text=vehicle.get("profile_arg", ""),
                            expect=vehicle.get("expect", "")),
                _wait(0.8),
                RoutineStep("key", "ctrl+t"), _wait(0.4)],
                "new tab routine")
        return ("browser", [RoutineStep("key", "ctrl+t")],
                "new tab routine")
    if low in ("switch back", "switch back to the previous tab",
               "previous tab", "go back to the search tab",
               "switch back to the search tab"):
        return ("browser", [RoutineStep("key", "ctrl+shift+tab")],
                "switch tab routine")
    m = re.match(r"(?:press|hit)\s+(.+)$", clause,
                 flags=re.IGNORECASE)
    if m:
        key = re.sub(r"\s+", "+", m.group(1).strip().lower())
        if key not in _SAFE_KEYS:
            return None
        return ("system_control", [RoutineStep("key", key)],
                "key routine")
    m = re.match(r"click\s+(?:on\s+)?(?:the\s+)?(.+)$", clause,
                 flags=re.IGNORECASE)
    if m:
        label = re.sub(r"\s+(?:button|link)$", "",
                       _clean_clause(m.group(1)),
                       flags=re.IGNORECASE)
        return ("browser", [RoutineStep("click", label)],
                "click routine")
    m = re.match(r"wait\s+(\d+(?:\.\d+)?)\s*(?:seconds?|s)?$", low)
    if m:
        return ("system_control",
                [_wait(min(30.0, float(m.group(1))))], "wait routine")
    # -- open (apps, sites, paths, lists) ----------------------------
    planned = _plan_play(clause) or _plan_open_list(
        clause, preferred_apps=preferred_apps, vehicle=vehicle)
    if planned:
        return planned
    return None


def _plan_goal(text: str, preferred_apps=None):
    """Whole-goal deterministic plan, or None. Compound goals are
    planned clause by clause and only executed when every clause
    planned -- never half a goal dressed as the whole."""
    for planner in (_plan_calculator, _plan_terminal,
                    _plan_write_save, _plan_play):
        planned = planner(text)
        if planned:
            return planned
    # Leading browser context: "In Brave, open YouTube, ..." /
    # "In Chrome, open Instagram ..." -- the named browser is
    # the vehicle for every navigation that follows, not a
    # clause of its own.  Splitting it as a clause ("In Brave")
    # planned nothing and the whole goal fell to the model lane
    # and errored pre-cursor (fix87).
    vehicle = None
    _veh = re.match(
        r"in\s+(brave|chrome|google\s+chrome)\s*,\s*(.+)$",
        text, flags=re.IGNORECASE)
    if _veh:
        _app = "brave" if "brave" in _veh.group(1).lower() \
            else "chrome"
        vehicle = {"app": _app, "opened": False,
                   "profile_arg": "",
                   "expect": "Brave" if _app == "brave"
                   else "Chrome"}
        text = _veh.group(2).strip()
    # "open <app> and search for X" keeps its app context.
    m = re.match(r"(?:open|launch)\s+([a-z][a-z ]*?)\s+and\s+"
                 r"(?:search|google)(?:\s+for)?\s+(.+)$", text,
                 flags=re.IGNORECASE)
    if m and vehicle is None:
        app, query = m.group(1).strip(), _clean_clause(m.group(2))
        if app.lower() in _SITES:
            planned = _site_steps(app, query)
            if planned:
                return planned[0], planned[1], "site search routine"
        if app.lower() == "brave":
            return _plan_clause(f"in brave search for {query}")
        opened = _open_app_steps(app, preferred_apps=preferred_apps)
        if opened:
            steps = list(opened[1]) + [
                _wait(0.8), RoutineStep("key", "ctrl+f"),
                _wait(0.4), RoutineStep("type", "", text=query),
                RoutineStep("key", "enter",
                            expect=query.split()[0])]
            return opened[0], steps, "app search routine"
    clauses = [c for c in re.split(
        r"\s*(?:;|,?\s+then\s+|\s+and\s+then\s+)\s*|"
        r"\s+and\s+(?=(?:open|launch|play|pause|resume|search|"
        r"write|type|save|close|scroll|set|go|switch|click|press|"
        r"next|wait|volume|brightness|tell|find|seek|exit|make|"
        r"just\s+tell)\b)|,\s+(?=(?:open|search|go|scroll|pause|"
        r"play|set|close|write|type|do\s+not|never|tell|find|"
        r"seek|exit|make)\b)", text,
        flags=re.IGNORECASE) if c and c.strip()]
    if not clauses or len(clauses) > 32:
        return None
    steps: List[RoutineStep] = []
    toggles: List[str] = []
    context = ""
    last_query = ""
    for clause in clauses:
        planned = _plan_clause(
            clause, context=context, vehicle=vehicle,
            preferred_apps=preferred_apps, last_query=last_query)
        if planned is None:
            return None
        toggle, clause_steps, _why = planned
        if clause_steps:
            toggles.append(toggle)
            steps += clause_steps
            steps.append(_wait(0.4))
        _clean = _clean_clause(clause)
        _search = re.search(
            r"\bsearch(?:\s+for)?\s+(.+)$", _clean,
            flags=re.IGNORECASE)
        if _search:
            last_query = _search.group(1)
        # Context: the app/site a clause opened governs the
        # next clause ("open gmail, search for X"; "open
        # instagram, go to reels"; "open whatsapp, tell me...").
        _opened = re.search(
            r"\b(?:open|launch)\s+(?:my\s+|the\s+)?"
            r"([a-z][a-z ]*?)(?:\s+(?:reels|messages|direct|"
            r"inbox))?$", _clean, flags=re.IGNORECASE)
        if _opened:
            name = _clean_clause(_opened.group(1)).lower()
            name = re.sub(r"\s+with\s+.*$", "", name)
            if name in _SITES or name in (
                    "whatsapp", "instagram", "gmail", "youtube"):
                context = name
            if name in ("chrome", "google chrome", "brave"):
                _app = "brave" if name == "brave" else "chrome"
                _prof = re.search(
                    r"\bprofile\s+(\d{1,3})\b", _clean,
                    flags=re.IGNORECASE)
                vehicle = {
                    "app": _app, "opened": True,
                    "profile_arg": (
                        f"--profile-directory=Profile "
                        f"{int(_prof.group(1))}" if _prof else ""),
                    "expect": "Brave" if _app == "brave"
                    else "Chrome"}
    if steps and steps[-1].action == "wait":
        steps.pop()
    if not steps or len(steps) > 64:
        return None
    toggle = max(toggles, key=lambda t: _TOGGLE_RANK.get(t, 0)) \
        if toggles else "browser"
    return toggle, steps, "deterministic desktop/browser routine"

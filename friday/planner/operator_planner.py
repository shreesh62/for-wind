"""Operator Planner — cross-environment, capability-based goal planning.

Per ADR-020: The planner is the brain. It receives a goal + observes
the current environment + queries the tool registry + produces an
optimal execution plan that reuses existing state.

This replaces app-specific planning with environment-agnostic
capability-based planning.

Key behaviors:
- Observe BEFORE planning (what's already open/available?)
- Select tools by CAPABILITY, not by app name
- Reuse existing state (skip unnecessary work)
- Verify GOAL COMPLETION, not action execution
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from friday.perception.environment import EnvironmentState
from friday.planner.decomposer import TaskStatus
from friday.planner.goal_parser import Goal, GoalParser
from friday.tools.registry import Tool, ToolCapability, ToolRegistry


@dataclass
class OperatorStep:
    """A single step in an operator plan.

    Unlike TaskStep, OperatorStep is tool-aware: it knows WHICH tool
    to use, what capability it needs, and whether existing state can
    be reused.
    """

    capability: ToolCapability
    tool_name: str
    target: str
    description: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    can_skip: bool = False  # True if existing state satisfies this
    skip_reason: str = ""
    expected_outcome: str = ""
    status: TaskStatus = TaskStatus.PENDING
    order: int = 0

    def __post_init__(self):
        # Only exact True skips a step ("false" must not fabricate
        # done work); unknown status is pending, never completed.
        self.can_skip = self.can_skip is True
        if isinstance(self.capability, str) and not isinstance(
                self.capability, ToolCapability):
            try:
                self.capability = ToolCapability(self.capability)
            except ValueError:
                pass  # invalid: OperatorPlan marks itself incomplete
        if isinstance(self.status, str) and not isinstance(
                self.status, TaskStatus):
            try:
                self.status = TaskStatus(self.status)
            except ValueError:
                self.status = TaskStatus.PENDING
        elif not isinstance(self.status, TaskStatus):
            self.status = TaskStatus.PENDING
        if isinstance(self.order, bool) or not isinstance(
                self.order, int) or self.order < 0:
            self.order = 0
        for attr, cap in (("tool_name", 200), ("target", 2000),
                          ("description", 2000), ("skip_reason", 500),
                          ("expected_outcome", 1000)):
            value = getattr(self, attr)
            setattr(self, attr, value[:cap]
                    if isinstance(value, str) else "")
        _params = {}
        if isinstance(self.parameters, dict):
            for k, v in list(self.parameters.items())[:50]:
                _key = str(k)[:100]
                if _key not in _params:  # collision: first wins
                    _params[_key] = v[:2000] \
                        if isinstance(v, str) else v
        self.parameters = _params
        self.order = min(self.order, 10000)

    def __repr__(self) -> str:
        from friday.planner._constraints import redacted_bounded
        return (f"OperatorStep(capability={self.capability!r}, "
                f"target={redacted_bounded(self.target, 120)!r}, "
                f"description="
                f"{redacted_bounded(self.description, 120)!r}, "
                f"parameters=<{len(self.parameters)} withheld>, "
                f"status={self.status!r})")


@dataclass
class OperatorPlan:
    """An environment-aware execution plan for a goal.

    The planner observes reality, then produces steps that:
    - Skip what's already done (app open, tab available)
    - Use the best available tool for each capability
    - Verify goal completion at the end
    """

    goal_text: str
    steps: List[OperatorStep] = field(default_factory=list)
    skipped_steps: int = 0
    environment_observations: Dict[str, Any] = field(default_factory=dict)
    incomplete: bool = False

    def __post_init__(self):
        self.goal_text = self.goal_text[:4000] \
            if isinstance(self.goal_text, str) else ""
        _raw = self.steps if isinstance(
            self.steps, (list, tuple)) else None
        self.steps = [s for s in _raw
                      if isinstance(s, OperatorStep)][:100] \
            if _raw is not None else []
        self.incomplete = self.incomplete is not False or _raw is None or (
            _raw is not None and len(self.steps) != len(_raw)) or \
            len({id(s) for s in self.steps}) != len(self.steps) or \
            any(not isinstance(s.capability, ToolCapability)
                for s in self.steps)
        if isinstance(self.skipped_steps, bool) or not isinstance(
                self.skipped_steps, int) or self.skipped_steps < 0:
            self.skipped_steps = 0
        self.skipped_steps = min(self.skipped_steps, 10000)
        if not isinstance(self.environment_observations, dict):
            self.environment_observations = {}
        else:
            self.environment_observations = dict(
                list(self.environment_observations.items())[:50])

    @property
    def total_steps(self) -> int:
        return len(self.steps)

    @property
    def actionable_steps(self) -> List[OperatorStep]:
        """Steps that actually need execution (not skipped)."""
        return [s for s in self.steps
                if getattr(s, "can_skip", False) is not True]

    @property
    def is_complete(self) -> bool:
        # An empty or truncated plan is not a completed goal, and
        # a plan whose every step was skipped did no work (skipped
        # beside completed may be state already satisfied).
        return bool(self.steps) \
            and getattr(self, "incomplete", False) is False and any(
            getattr(s, "status", None) is TaskStatus.COMPLETED
            for s in self.steps) and all(
            getattr(s, "status", None) is TaskStatus.COMPLETED
            or getattr(s, "status", None) is TaskStatus.SKIPPED
            for s in self.steps)

    @property
    def progress(self) -> float:
        if not self.steps or getattr(self, "incomplete", False) is not False:
            return 0.0
        if all(getattr(s, "status", None) is TaskStatus.SKIPPED
               for s in self.steps):
            return 0.0
        done = sum(1 for s in self.steps
                   if getattr(s, "status", None) is TaskStatus.COMPLETED
                   or getattr(s, "status", None) is TaskStatus.SKIPPED)
        return done / len(self.steps)

    def next_step(self) -> Optional[OperatorStep]:
        for s in self.steps:
            if getattr(s, "status", None) is TaskStatus.PENDING \
                    and getattr(s, "can_skip", False) is not True:
                return s
        return None


class OperatorPlanner:
    """Cross-environment planner for the General Operator.

    Uses LLM reasoning to decompose arbitrary goals into capability-based
    steps. No task-specific pipelines. The LLM thinks about requirements;
    the tool registry provides capabilities; the executor runs them.

    Usage:
        planner = OperatorPlanner(registry=tool_registry, model_router=router)
        plan = planner.plan("Research laptops and create a report", env_state=env)
    """

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        model_router=None,
    ) -> None:
        self._registry = registry
        self._parser = GoalParser()
        self._model_router = model_router
        self._llm_decomposer = None
        if model_router:
            from friday.planner.llm_decomposer import LLMDecomposer
            self._llm_decomposer = LLMDecomposer(model_router=model_router)

    def plan(
        self,
        goal_text: str,
        env_state: Optional[EnvironmentState] = None,
        memory_context: str = "",
    ) -> OperatorPlan:
        """Generate a requirements-driven plan for an arbitrary goal.

        Per ADR-021: Requirements Discovery → Capability Planning.
        Reason about WHAT must be true, then compose capabilities to satisfy it.
        No workflow templates. No task-type special cases.

        Args:
            goal_text: What the user wants to achieve
            env_state: Current environment (what's already running/open)
            memory_context: Optional recalled context (preferences, prior facts)
                passed to the decomposer. Defaulted to "" so existing callers are
                unaffected.

        Returns:
            OperatorPlan with capability-based steps
        """
        from friday.planner._constraints import bounded_goal
        self.last_llm_error = ""
        # Per-plan flag: a previous plan's incomplete state must
        # not leak into (or be cleared by) this one.
        self._decomposition_incomplete = False
        goal_text = bounded_goal(goal_text, 4000)
        memory_context = bounded_goal(memory_context, 4000)
        plan = OperatorPlan(goal_text=goal_text)

        if env_state:
            # Observations ride along in plan dicts/logs: cap and
            # redact window titles (a title can carry a secret).
            _apps = env_state.running_apps if isinstance(
                getattr(env_state, "running_apps", None),
                (list, tuple)) else []
            _wins = env_state.open_windows if isinstance(
                getattr(env_state, "open_windows", None),
                (list, tuple)) else []
            from friday.planner._constraints import redacted_bounded
            plan.environment_observations = {
                "foreground": redacted_bounded(
                    str(env_state.foreground_window or ""), 200),
                "apps_running": [redacted_bounded(
                    str(getattr(a, "name", "")), 100)
                    for a in _apps[:10]],
                "windows_open": [redacted_bounded(
                    str(getattr(w, "title", "")), 200)
                    for w in _wins[:10]],
            }

        # PRIMARY PATH: LLM decomposes the goal into capability steps directly.
        # The LLM already reasons about requirements implicitly when decomposing.
        # (Requirements Discovery is available separately for verification.)
        capabilities_needed = self._goal_to_capabilities(
            self._parser.parse(goal_text), goal_text, memory_context
        )

        if not isinstance(capabilities_needed, (list, tuple)):
            capabilities_needed = []
            plan.incomplete = True
        elif len(capabilities_needed) > 20:
            plan.incomplete = True
        if getattr(self, "_decomposition_incomplete", False) is not False:
            plan.incomplete = True
        # For each capability, find the best tool and check if skippable
        order = 0
        from friday.planner._constraints import redacted_bounded
        for _entry in capabilities_needed[:20]:
            # Entries are (cap, target, desc) or, for the
            # send/draft lane, (cap, target, desc, parameters)
            # where parameters carry the exact recipient/body
            # binding. Target/desc are redacted for display;
            # parameters are the execution binding itself.
            cap, target, desc = _entry[0], _entry[1], _entry[2]
            _params = _entry[3] if len(_entry) > 3 else {}
            if not isinstance(_params, dict):
                _params = {}
                plan.incomplete = True
            target = redacted_bounded(str(target), 2000)
            desc = redacted_bounded(str(desc), 500)
            tool = self._select_tool(cap, env_state)
            can_skip, skip_reason = self._check_skippable(cap, target, env_state)

            step = OperatorStep(
                capability=cap,
                tool_name=tool.name if tool else "unknown",
                target=target,
                description=desc,
                parameters=dict(_params),
                can_skip=can_skip,
                skip_reason=skip_reason,
                status=TaskStatus.SKIPPED if can_skip else TaskStatus.PENDING,
                order=order,
            )

            if can_skip:
                plan.skipped_steps += 1

            plan.steps.append(step)
            order += 1

        # Always end with goal verification (once).
        if not plan.steps or plan.steps[-1].capability not in (
                ToolCapability.VERIFY_GOAL, ToolCapability.VERIFY_RESULT):
            verify_tool = self._select_tool(
                ToolCapability.VERIFY_GOAL, env_state)
            plan.steps.append(OperatorStep(
                capability=ToolCapability.VERIFY_GOAL,
                tool_name=verify_tool.name if verify_tool
                else "verification.check_goal",
                target=redacted_bounded(goal_text, 500),
                description="Verify goal completion",
                order=order,
            ))

        return plan

    def _goal_to_capabilities(
        self, goal: Goal, goal_text: str = "", memory_context: str = ""
    ) -> List[tuple]:
        """Convert a goal into required capabilities.

        STRUCTURAL OVERRIDE: if the goal text clearly asks to OPERATE a website
        (login, logout, click, post, etc.), bypass the LLM decomposer entirely and
        emit a NAVIGATE + OPERATE_WEBSITE pair. The LLM on this tier can't reliably
        distinguish "operate Instagram" from "research about Instagram", and wrong
        decomposition means the WebAgent never gets invoked. This is not app-specific
        logic — it's a generic detection of interaction-intent that works for any site.

        PRIMARY: LLM decomposition (reasons about what the goal requires).
        FALLBACK: generic capability inference (only when LLM unavailable).

        Per ADR-021: no static workflow templates. The LLM reasons about
        requirements; the static path is a minimal generic fallback.
        """
        text = goal_text or goal.raw_text
        from friday.planner._constraints import (
            categories_in, has_word, positive_text, prohibited_categories)
        # Only the requested part of the goal can trigger site
        # operation, at word boundaries ("likely"/"postal"/"shares"
        # are not like/post/share), and a research/writing goal
        # ABOUT a site is never an instruction to operate it.
        positive = positive_text(text)
        text_lower = positive.lower()
        # Inert shapes first: a quoted/reported instruction is
        # content to discuss, never an order to this agent
        # ("'delete all files' is what the popup said" planned
        # DELETE_FILE; "the email says 'send money', is it a
        # scam" planned SEND_EMAIL), and an explicitly deferred
        # task ("summarise notes.txt later, not now", "kal
        # summary banana, abhi mat karo") must not run now --
        # there is no scheduling capability here, so say
        # incomplete. An independent own clause after the
        # reported one ("teacher said submit homework, and
        # open chrome") keeps its own lane.
        _raw_lower = text.lower()
        _own_clause = bool(re.search(
            r",\s*(?:and|then)\s+(?:open|search|play|read|"
            r"write|create|find|check)\b", _raw_lower))
        _reported = bool(
            re.match(r"\s*['\"‘“][^'\"’”]*['\"’”]\s+is what\b",
                     text)
            or (re.search(
                r"\b(?:he|she|they|teacher|mom|papa|usne|"
                r"unhone|email|popup|message)\b[^.]*\b(?:said|"
                r"says|bola|boli|kaha|asked me to)\b",
                _raw_lower)
                and (re.search(r"['\"‘“][^'\"’”]+['\"’”]", text)
                     or re.search(
                         r"\b(?:what should i do|is it|just tell "
                         r"me|do not do it|don't do it)\b",
                         _raw_lower))))
        _deferred = bool(
            # "saying not now" is exact body content and
            # "abhi mat bhejo" is a draft/no-send marker for
            # the send lane, not a deferred task.
            re.search(r"(?:,|\bbut|\blater)\s*not now\b"
                      r"|\babhi mat\s+(?!bhejo|bhej|pathav)",
                      _raw_lower)
            or re.search(
                r"\bkal\b[^.]*\b(?:banana|padhna|karna|"
                r"bhejna|chalana|banav|karaycha)\b", _raw_lower)
            or (re.search(r"\blater\s*\.?$", _raw_lower)
                and not re.search(r"\bfor later\b", _raw_lower)
                and re.match(
                    r"\s*(?:summarise|summarize|read|draft|"
                    r"create|make|prepare|extract|compare|"
                    r"research|write|analyse|analyze)\b",
                    _raw_lower)))
        # A recurring task ("every morning at 8 send me the
        # news", "daily at 8 am send the weather", "har roz
        # subah news bhejo", "check price every day and
        # alert me") is scheduling work with no generic
        # capability: it must never run once, now, and claim
        # the schedule done. Recurrence inside an exact
        # message body ("saying every day is good") is
        # content, not a schedule.
        _no_body = re.split(r"\bsaying\b|['\"‘“]",
                            _raw_lower)[0]
        # A future-day imperative is deferred work, not a
        # task for now ("delete temp.txt tomorrow" planned
        # DELETE_FILE, "udya notes.txt vach" read it now).
        # A topic ("essay about tomorrow"), a question
        # (weather/calendar tomorrow) and an exact message
        # body stay in their own lanes.
        _future_imperative = bool(
            re.search(r"\b(?:tomorrow|udya)\b", _no_body)
            and not re.search(r"\babout\s+tomorrow\b",
                              _no_body)
            and (re.match(
                r"\s*(?:delete|remove|send|email|message|"
                r"buy|book|call|move|rename|create|write|"
                r"draft|summarise|summarize|read|open|play|"
                r"backup|pay|order|udya)\b", _raw_lower)
                or re.search(
                    r"\budya\s+(?:delete|kar|pathav|vach)\b",
                    _no_body)))
        _recurring = bool(re.search(
            r"\b(?:every|each)\s+(?:day|morning|evening|"
            r"night|week|hour|monday|tuesday|wednesday|"
            r"thursday|friday|saturday|sunday)\b"
            r"|^\s*daily\b|\bhar\s+(?:roz|din)\b"
            r"|\broz\s+(?:subah|shaam|raat)\b", _no_body))
        if (_reported or _deferred or _recurring
                or _future_imperative) and not _own_clause:
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        # Extracting/listing email addresses FROM a source is
        # a read+transform, never a send: the noun "email"
        # must not pull it into the send lane.
        _extract_addresses = bool(re.search(
            r"^\s*(?:extract|list|find|show|get)\b[^.]*"
            r"\b(?:email|emails|e-mail)\b[^.]*"
            r"\b(?:from|in)\b[^.]*\."
            r"(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json)\b",
            _raw_lower))
        # Send/draft lane first: a consequential send binds an
        # exact recipient + exact/generated body deterministically.
        # The site-operate override and the LLM decomposer must
        # never paraphrase the body, invent a recipient, or turn
        # a draft/deferred/negated shape into a send.
        from friday.planner.send_lane import (
            intent_to_caps, parse_send_goal)
        _send_intent = None if _extract_addresses \
            else parse_send_goal(text)
        if _send_intent is not None:
            _caps, _incomplete = intent_to_caps(
                _send_intent, text, ToolCapability.SEND_EMAIL,
                ToolCapability.SEND_MESSAGE,
                ToolCapability.GENERATE_TEXT,
                ToolCapability.READ_FILE,
                ToolCapability.VERIFY_GOAL)
            if _incomplete:
                self._decomposition_incomplete = True
            return _caps
        interaction_verbs = ["log in", "login", "sign in", "log out",
                             "logout", "sign out", "post", "click",
                             "fill", "submit", "compose", "reply",
                             "follow", "like", "share", "subscribe",
                             "unsubscribe", "delete", "settings",
                             "profile", "menu", "dm", "send message",
                             "send email"]
        site_indicators = ["instagram", "youtube", "gmail", "whatsapp",
                           "twitter", "facebook", "linkedin", "reddit"]
        has_site = has_word(text_lower, site_indicators) or bool(
            re.search(r"\b[\w-]+\.(?:com|org|io|net|in)\b",
                      text_lower)) or "http" in text_lower
        has_interaction = has_word(text_lower, interaction_verbs)
        research_shaped = bool(re.match(
            r"\s*(?:research|compare|explain|write|draft|essay|"
            r"summarize|summarise|tell me|what|how|why|find out)\b",
            text_lower)) or "how to" in text_lower
        prohibited = prohibited_categories(text)
        verb_cats = categories_in(positive)
        if has_site and has_interaction and not research_shaped \
                and not (prohibited & verb_cats & {"delete", "post",
                                                   "communicate"}):
            from friday.actions.url_resolve import resolve_target_url
            url = resolve_target_url(positive)
            caps = []
            if url:
                caps.append((ToolCapability.NAVIGATE_URL, url,
                             f"Navigate to {url}"))
            caps.append((ToolCapability.OPERATE_WEBSITE, text,
                         f"Operate website: {text[:60]}"))
            return caps

        # PRIMARY: LLM-powered decomposition (requirements-aware)
        if self._llm_decomposer:
            try:
                result = self._llm_decomposer.decompose_sync(
                    text, context=memory_context or ""
                )
                self._decomposition_incomplete = \
                    getattr(result, "incomplete", False) is not False
                if getattr(result, "from_llm", False) is True \
                        and result.steps:
                    # Validate every model capability against the
                    # goal: unknown capabilities are dropped (never
                    # reinterpreted as an app launch), and a
                    # consequential capability the goal does not ask
                    # for -- or explicitly prohibits -- is dropped.
                    # "Research laptops, do not email" must not come
                    # back with send/delete/run steps attached.
                    from friday.planner._constraints import (
                        categories_in, positive_text,
                        prohibited_categories)
                    goal_cats = categories_in(positive_text(text))
                    prohibited = prohibited_categories(text)
                    cap_cats = {
                        ToolCapability.SEND_MESSAGE: {"communicate"},
                        ToolCapability.SEND_EMAIL: {"communicate"},
                        ToolCapability.DELETE_FILE: {"delete"},
                        ToolCapability.RUN_COMMAND: {"run"},
                        ToolCapability.MOVE_FILE: {"file"},
                        ToolCapability.EDIT_FILE: {"file"},
                        ToolCapability.UPLOAD_FILE: {"file", "post"},
                        ToolCapability.DOWNLOAD_FILE: {"file"},
                        ToolCapability.CREATE_FILE: {"file"},
                        ToolCapability.CREATE_DOCUMENT: {"file"},
                        # Autonomous website operation can send/post/
                        # delete/pay: it needs a goal category that
                        # asks for interaction, and no prohibition.
                        ToolCapability.OPERATE_WEBSITE: {
                            "communicate", "post", "delete",
                            "payment", "call", "run", "file", "open"},
                    }
                    capabilities = []
                    seen_consequential = set()
                    _result_steps = result.steps \
                        if isinstance(result.steps, (list, tuple)) else []
                    if not isinstance(result.steps, (list, tuple)):
                        self._decomposition_incomplete = True
                    for step in _result_steps:
                        try:
                            cap = ToolCapability(step.capability)
                        except (ValueError, TypeError, AttributeError):
                            self._decomposition_incomplete = True
                            continue
                        needed = cap_cats.get(cap)
                        if needed is not None:
                            if needed & prohibited:
                                # Dropped model step: the kept
                                # plan is not the proposed plan.
                                self._decomposition_incomplete = True
                                continue
                            if cap in (ToolCapability.SEND_MESSAGE,
                                       ToolCapability.SEND_EMAIL,
                                       ToolCapability.DELETE_FILE,
                                       ToolCapability.RUN_COMMAND,
                                       ToolCapability.UPLOAD_FILE,
                                       ToolCapability.OPERATE_WEBSITE) \
                                    and not (needed & goal_cats):
                                self._decomposition_incomplete = True
                                continue
                        if cap in (ToolCapability.CLICK_ELEMENT,
                                   ToolCapability.TYPE_TEXT):
                            # A click/type whose own label names a
                            # prohibited act ("click send button")
                            # is that act, not a preparatory step.
                            _label_cats = categories_in(
                                f"{step.target} {step.description}")
                            if _label_cats & prohibited:
                                self._decomposition_incomplete = True
                                continue
                        if cap in cap_cats:
                            key = (cap, str(step.target).lower())
                            if key in seen_consequential:
                                self._decomposition_incomplete = True
                                continue
                            seen_consequential.add(key)
                        capabilities.append(
                            (cap, step.target, step.description))
                    if not capabilities:
                        return self._generic_capabilities(goal, text)
                    interaction_caps = {
                        ToolCapability.CLICK_ELEMENT,
                        ToolCapability.TYPE_TEXT,
                        ToolCapability.SCROLL,
                    }
                    has_interactions = any(
                        c[0] in interaction_caps for c in capabilities)
                    has_nav = any(c[0] in (
                        ToolCapability.NAVIGATE_URL,
                        ToolCapability.OPEN_APPLICATION)
                        for c in capabilities)
                    if has_interactions and has_nav \
                            and len(capabilities) >= 3:
                        capabilities = [
                            (ToolCapability.NAVIGATE_URL,
                             capabilities[0][1], capabilities[0][2]),
                            (ToolCapability.OPERATE_WEBSITE, text,
                             f"Operate website: {text[:60]}"),
                        ]
                    return capabilities
            except Exception as exc:
                self.last_llm_error = type(exc).__name__
        # (last_llm_error is reset per plan() call below)

        # FALLBACK: generic capability inference (LLM unavailable only)
        return self._generic_capabilities(goal, text)

    def _generic_capabilities(self, goal: Goal, text: str) -> List[tuple]:
        """Minimal generic fallback — infers capabilities from goal shape.

        NOT a workflow library. This is a last-resort heuristic when the
        LLM is unavailable. It infers capabilities from what the goal
        structurally requires (gather info? produce content? save? send?).
        """
        from friday.planner._constraints import (
            categories_in, has_word, positive_text,
            prohibited_categories)
        from friday.planner.query_extractor import extract_search_query

        # Only the requested part of the goal, at word boundaries:
        # "do not email or save" invents neither a send nor a file,
        # and "admin profile" is not dm+file.
        positive = positive_text(text)
        text_lower = positive.lower()
        caps = []
        if not positive.strip():
            # Prohibition-only goal: nothing was requested, so
            # inventing an app launch from the prohibited text
            # would do the opposite of what was asked.
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        if re.fullmatch(
                r"(?:shutdown|shut down|restart|reboot|lock|"
                r"sleep|hibernate)(?:\s+(?:the\s+)?"
                r"(?:computer|pc|laptop|system|machine))?",
                text_lower.strip()):
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        _cats = categories_in(positive)
        # Desktop shapes with no generic capability (tab
        # close/other, window minimize/snap, volume/
        # brightness adjust, new tab): a compound goal
        # claimed complete on its covered half alone
        # ("open chrome and close other tabs" navigated
        # and called it done; "open new tab" navigated to
        # the words "new tab").  Mark uncovered wherever
        # the shape sits; research about them stays clean.
        if not re.search(r"\bhow to\b", text_lower) and not \
                re.match(
                    r"\s*(?:research|compare|explain|write|"
                    r"draft|essay|summarize|summarise|"
                    r"tell me|what|how|why|find out)\b",
                    text_lower) and (
                re.search(
                    r"\b(?:close|band)\b[^.]*\btabs?\b"
                    r"|\btabs?\b[^.]*\bband\b"
                    r"|\bnew\s+tab\b"
                    r"|\b(?:minimi[sz]e|maximi[sz]e|snap)\b"
                    r"[^.]*\bwindow\b"
                    r"|\bwindow\b[^.]*\b(?:minimi[sz]e|"
                    r"maximi[sz]e|snap|band)\b"
                    r"|\bfull\s?screen\b"
                    r"|\b(?:volume|awaaz|brightness)\b[^.]*"
                    r"\b(?:kam|badhao|badha|percent|mute|"
                    r"unmute)\b"
                    r"|\b(?:volume|brightness)\s+(?:up|down)\b"
                    r"|\b(?:increase|decrease|raise|lower)\b"
                    r"[^.]*\b(?:volume|brightness)\b"
                    r"|\b(?:kam|badhao)\b[^.]*"
                    r"\b(?:volume|awaaz|brightness)\b",
                    text_lower)):
            self._decomposition_incomplete = True
        # Research/how-to/write-about goals mention consequential
        # verbs as topics, not instructions: "research how to
        # delete an account, do not do it" must never plan a
        # delete (or send) step.
        _research_shaped_early = bool(re.match(
            r"\s*(?:research|compare|explain|write|draft|essay|"
            r"summarize|summarise|tell me|what|how|why|find out)\b",
            text_lower)) or "how to" in text_lower
        _needs_delete = "delete" in _cats and \
            not _research_shaped_early
        _explicit_create = has_word(
            text_lower, ["write", "create", "generate", "save",
                         "compose", "draft", "produce"])

        needs_info = has_word(text_lower,
                              ["research", "find", "search", "look up",
                               "what", "who", "how"])
        # A content NOUN alone is not a create request:
        # "print/convert/send report.pdf" mentions a report
        # but asks to handle the file, not write prose.
        # Nouns need a create verb beside them.
        _create_verbs = has_word(
            text_lower, ["write", "create", "generate",
                         "compose", "draft", "produce"])
        needs_content = has_word(text_lower,
                                 ["write", "create", "generate",
                                  "summary", "compose",
                                  "draft", "compare", "comparison",
                                  "produce", "summarize",
                                  "summarise", "translate",
                                  "explain", "plan", "itinerary",
                                  "samjhao", "समजाव",
                                  "cite",
                                  "citation"]) or (
            _create_verbs and has_word(
                text_lower,
                ["report", "spreadsheet", "table", "list",
                 "document", "paper", "essay", "brief"])) or bool(
            # A deliverable noun as the goal head is the
            # imperative itself ("report/document/list an
            # overview of jazz"), unlike a noun handled by
            # another verb ("print/convert report.pdf").
            re.match(
                r"\s*(?:report|spreadsheet|table|list|"
                r"document|paper|essay|brief)\b(?!\.\w)",
                text_lower))
        # A filename/document mention is not a create request:
        # "read report.pdf" must not plan CREATE_FILE. File
        # output needs an explicit save/create shape (or a
        # spreadsheet/table deliverable).
        # "put it in data.csv" / "store the results in
        # report.md" / "export to out.xlsx": a placement
        # verb aimed at a named file is a save shape even
        # without save/create/write.  The destination must
        # be file-shaped, so "put it in the bin" /
        # "store it in memory" invent no file.
        _save_shape = bool(re.search(
            r"\b(?:put|store|export|dump)\b[^.;]{0,60}?"
            r"\b(?:in|into|to|as)\s+(?:a\s+|the\s+|an\s+)?"
            r"[\w][\w ._-]*\.(?:txt|md|csv|docx|xlsx|pdf|"
            r"json|log|pptx)\b", text_lower))
        needs_file = _save_shape or has_word(
            text_lower,
            ["save", "spreadsheet", "excel",
             "table"]) or (
            _explicit_create and (
                has_word(text_lower, ["file", "document"])
                or any(ext in text_lower for ext in
                       [".txt", ".docx", ".md", ".csv",
                        ".xlsx", ".pdf"])))
        # Research + explicit send clause is a compound, not
        # research-only: "research laptops and email the
        # report to mom" claimed complete with no send step.
        # A bare research topic mentioning email ("research
        # email marketing") has no send clause and stays.
        _compound_send = bool(re.search(
            r"\b(?:and|then|aur|phir)\s+(?:email|send|message|"
            r"dm|forward)\b[^.]*\bto\b", text.lower()))
        needs_send = has_word(text_lower,
                              ["email", "send", "message", "dm"]) \
            and (not _research_shaped_early or _compound_send)
        # Payment and research-topic shapes are not messages:
        # "send money to Rahul" planned SEND_MESSAGE with body
        # "money"; "email marketing research" emailed a topic.
        if re.match(r"send\s+(?:money|payment|paise|rent|\d)",
                    text_lower) or (
                "research" in text_lower
                and not _compound_send
                and not has_word(text_lower, ["saying"])):
            needs_send = False
        if _compound_send and has_word(
                text_lower, ["report", "summary", "document",
                             "results", "findings"]):
            needs_content = True
        # Reading mail is not sending it: "read my emails"
        # planned SEND_MESSAGE because the plural noun matched
        # the email verb stem.  A read/check/view shape with
        # no send/reply/forward verb never sends.
        _read_mail = has_word(
            text_lower, ["read", "check", "view", "show"]) and \
            has_word(text_lower,
                     ["email", "emails", "inbox", "mail",
                      "messages"]) and not has_word(
            text_lower, ["send", "reply", "forward", "write",
                         "compose", "draft"])
        if _read_mail:
            needs_send = False
        # Draft-only: "email mom do not send yet just draft"
        # is content generation; the prohibited send verb
        # must not re-enter through the noun "email".
        from friday.planner._constraints import (
            prohibited_text as _prohibited_text_early)
        if has_word(text_lower, ["draft"]) and has_word(
                _prohibited_text_early(text).lower(),
                ["send", "email", "message"]):
            needs_send = False
        needs_nav = has_word(text_lower,
                             ["open", "go to", "navigate", "instagram",
                              "youtube", "gmail"])

        if needs_info and needs_file:
            needs_content = True

        # Structural desktop shapes the word-soup below
        # misroutes: local file read (not web search / file
        # creation), multi-app open (not one URL), settings
        # toggle (not website operation), terminal command
        # (not an app named after the command).
        _file_m = re.search(
            r"\b([\w][\w ._-]*\.(?:txt|md|pdf|docx|xlsx|csv|"
            r"pptx|log|json))\b", positive, re.IGNORECASE)

        def _named_file(raw):
            """The filename inside a greedy match.

            The match swallows its governing verb and any
            following clause ("summarise quarterly report.pdf
            save to summary.txt" read a file by that whole
            name). Drop leading instruction words, keep a
            spaced name, and stop at the first extension.
            """
            tokens = str(raw or "").strip(" .,;:").split()
            # "draft an email from notes.txt" / "verify the
            # sum in budget.xlsx": the filename follows the
            # source preposition, whatever content words
            # precede it. A spaced name after it survives.
            _ext_at = next(
                (i for i, tok in enumerate(tokens)
                 if re.search(r"\.(?:txt|md|pdf|docx|xlsx|csv|"
                              r"pptx|log|json|py|js|ts|java|c|"
                              r"cpp|html|css|yaml|yml|toml)$",
                              tok, re.IGNORECASE)), None)
            if _ext_at:
                _prep_at = None
                for i, tok in enumerate(tokens[:_ext_at]):
                    word = tok.lower().strip(".,;:")
                    if word in ("from", "using") or (
                            word in ("in", "of", "on")
                            and tokens[0].lower() in (
                                "verify", "check", "calculate",
                                "compute", "analyse", "analyze",
                                "read", "open", "count", "show",
                                "extract", "first", "last",
                                # "fix the bug in app.py" /
                                # "edit error in main.js": the
                                # code file follows the
                                # preposition (crazy138).
                                "fix", "edit", "debug", "correct",
                                "update", "modify")):
                        _prep_at = i
                if _prep_at is not None:
                    tokens = tokens[_prep_at + 1:]
            _lead = {
                "read", "open", "find", "summarise", "summarize",
                "translate", "explain", "describe", "count",
                "spell", "grammar", "proofread", "fix", "correct",
                "replace", "edit", "append", "update", "modify",
                "compare", "diff", "rewrite", "rephrase",
                "paraphrase", "draft", "compose", "write",
                "create", "make", "generate", "calculate",
                "compute", "verify", "check", "analyse",
                "analyze", "from", "based", "on", "using",
                "with", "the", "a", "an", "my", "please", "head",
                "tail", "show", "search", "look", "extract",
                "save", "copy", "move", "rename", "delete",
                "remove", "archive", "share", "upload",
                "download", "print", "convert", "merge", "split",
                "backup", "in", "of", "to", "for", "into", "as",
                "total", "totals", "sum", "preview"}
            while len(tokens) > 1 and "." not in tokens[0] \
                    and tokens[0].lower().strip(".,;:") in _lead:
                tokens.pop(0)
            kept = []
            for tok in tokens:
                kept.append(tok.strip(".,;:"))
                if re.search(r"\.(?:txt|md|pdf|docx|xlsx|csv|"
                             r"pptx|log|json|py|js|ts|java|c|cpp|"
                             r"html|css|yaml|yml|toml)$",
                             tok, re.IGNORECASE):
                    break
            return " ".join(kept) or str(raw or "").strip()

        _file_name = _named_file(_file_m.group(1)) if _file_m else ""
        _all_files = []
        for _tok in re.findall(
                r"\b([\w][\w_-]*\.(?:txt|md|pdf|docx|xlsx|csv|"
                r"pptx|log|json))\b", positive, re.IGNORECASE):
            if _tok.lower() not in [f.lower() for f in _all_files]:
                _all_files.append(_tok)
        # An explicit DESTINATION is governed by a save shape
        # ("save to out.md", "summary.txt mein save karo",
        # "summary.txt मध्ये सेव्ह कर"). A second named file
        # without one is another SOURCE ("draft from
        # resume.txt and job.txt" created over job.txt).
        _dest_m = re.search(
            r"\b(?:save|export|write|put|store|dump)\b[^.;]{0,60}?"
            r"\b(?:to|as|in|into)\s+(?:a\s+|the\s+|an\s+)?"
            r"([\w][\w_-]*\.(?:txt|md|csv|docx|xlsx|pdf|json|"
            r"log|pptx|py|js|ts|java|c|cpp|html|css|yaml|"
            r"yml|toml))\b", positive, re.IGNORECASE) \
            or re.search(
            r"\b([\w][\w_-]*\.(?:txt|md|csv|docx|xlsx|pdf|json|"
            r"log|pptx))\s+(?:mein|me|madhe|मध्ये)\s+"
            r"(?:save|सेव्ह)\b", positive, re.IGNORECASE)
        _explicit_dest = _dest_m.group(1) if _dest_m else ""
        _code_files = []
        for _tok in re.findall(
                r"\b([\w][\w_-]*\.(?:py|js|ts|java|c|cpp|html|"
                r"css|yaml|yml|toml))\b", positive, re.IGNORECASE):
            if _tok.lower() not in [f.lower()
                                    for f in _code_files]:
                _code_files.append(_tok)

        # Preview / ask-first guard: "show me a preview before
        # moving", "ask me before deleting", "what you would
        # delete" ask to SEE the consequential act, not do it.
        # There is no generic preview capability, so the plan
        # is honestly incomplete -- never a MOVE/DELETE step
        # wearing a preview's clothes.
        _preview_guard = bool(re.search(
            r"\bpreview\b|\bdry[-\s]?run\b"
            r"|\bshow me (?:first|what you would)\b"
            r"|\bask (?:me )?before\b"
            r"|\bbefore (?:moving|deleting|renaming|removing|"
            r"organising|organizing|cleaning)\b", text_lower))
        if _preview_guard and has_word(
                text_lower,
                ["move", "moving", "rename", "renaming", "delete",
                 "deleting", "remove", "organise", "organize",
                 "clean", "duplicate", "duplicates", "files",
                 "photos", "downloads", "folder"]) \
                and not _research_shaped_early:
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]

        # Previewing a named file is just reading it.
        if _preview_guard and _file_m and not has_word(
                text_lower,
                ["move", "rename", "delete", "remove",
                 "organise", "organize", "clean"]):
            return [(ToolCapability.READ_FILE, _file_name,
                     "Read the local file")]

        # Work with no generic capability must not be
        # misrouted into a neighbouring one: uninstalling is
        # not deleting a file, a timer/reminder is not opening
        # an app named after the sentence, archiving mail is
        # not sending it, a playlist is not generated prose,
        # and transcription is not creating an empty file.
        # Research/writing ABOUT these stays research. A
        # question about MY calendar/meetings is local state
        # even in what-shape ("what is on my calendar
        # tomorrow" web-searched the sentence and would
        # invent meetings); research about calendar apps
        # (no my/today/tomorrow) stays research.
        _my_calendar = (
            (has_word(text_lower, ["calendar"]) and has_word(
                text_lower, ["my", "tomorrow", "today",
                             "udya", "kal"]))
            or (has_word(text_lower,
                         ["meetings", "appointments"])
                and has_word(
                    text_lower, ["tomorrow", "today", "udya",
                                 "kal"]))) and not has_word(
            text_lower, ["app", "apps", "online", "best"])
        if _my_calendar or (not _research_shaped_early and (
                re.search(r"\b(?:uninstall|install)\b", text_lower)
                or re.search(r"\bremove\b[^.]*\bapp\b", text_lower)
                or re.search(r"\bupdate\b[^.]*\bapps?\b",
                             text_lower)
                or re.search(
                    r"\b(?:set|start|create|add)\b[^.]*"
                    r"\b(?:timer|alarm|reminder)\b"
                    r"|\bremind me\b|\btimer for\b"
                    r"|\bschedule (?:a|the|meeting|event)\b"
                    r"|\b(?:add|check|show)\b[^.]*\bcalendar\b"
                    r"|\bcalendar\b[^.]*\b(?:tomorrow|today)\b",
                    text_lower)
                or (re.search(r"\b(?:make|create|build|generate)\b"
                              r"[^.]*\bplaylist\b", text_lower)
                    and has_word(text_lower,
                                 ["liked", "songs", "spotify",
                                  "music"]))
                or re.search(r"\btranscri(?:be|ption|bing)\b",
                             text_lower)
                or re.search(r"\barchive\b[^.]*\b(?:emails?|mail|"
                             r"inbox|messages)\b", text_lower))):
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]

        # A local collection question ("find duplicate files
        # in downloads", "largest files in downloads") is
        # about THIS machine: never a web search and never
        # generated prose. No generic listing capability
        # exists, so say incomplete. An explicit delete/move
        # of the found files keeps its consequential plan.
        if re.search(
                r"\b(?:find|list|show|search|look for)\b[^.]*"
                r"\b(?:duplicates?|largest|large|biggest|files?|"
                r"photos?|images?)\b[^.]*"
                r"\b(?:downloads?|documents?|pictures?|folder|"
                r"desktop|laptop|computer)\b", text_lower) \
                and not has_word(
                    text_lower,
                    ["web", "online", "google", "internet",
                     "delete", "remove", "move", "rename"]) \
                and not _research_shaped_early:
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]

        # Form data-entry from a named source is gated work:
        # read the source and the form, then stop honestly --
        # no generic form-fill capability exists, and typing
        # the goal sentence into the form (or submitting)
        # is never the task ("show me before submitting").
        if _file_m and has_word(text_lower, ["form"]) and (
                has_word(text_lower,
                         ["fill", "enter", "type", "using"])
                or "show me before" in text_lower):
            for _each in _all_files[:4]:
                if _each.lower() != _explicit_dest.lower():
                    caps.append((ToolCapability.READ_FILE, _each,
                                 "Read the local file"))
            caps.append((ToolCapability.READ_DOM, positive,
                         "Read the current page"))
            self._decomposition_incomplete = True
            return caps

        # Live compare / price / news work gathers first: a
        # comparison or briefing generated with no search is
        # invented prices/news wearing sources' clothes
        # ("compare prices online, save to prices.md" and
        # "today's news briefing" never searched). A named
        # local source keeps the file lane below; a compound
        # send clause keeps its gated send step.
        _src_files = [f for f in (_all_files + _code_files)
                      if f.lower() != _explicit_dest.lower()]
        _live_compare = not _src_files and (
            (has_word(text_lower,
                      ["compare", "comparison", "cheaper",
                       "cheapest", "tulna"])
             and has_word(text_lower,
                          ["online", "sources", "source",
                           "price", "prices", "cheaper",
                           "cheapest", "saath", "sobat"]))
            or re.search(r"\bcompare\s+\w+\s+karo\b", text_lower)
            # A live price/fare check is the same gather-first
            # shape ("check flight prices online", "price
            # check karo headphones ka online" were verify-
            # only; answering without searching invents fares).
            or (has_word(text_lower,
                         ["price", "prices", "fare", "fares"])
                and has_word(text_lower,
                             ["online", "sources", "source"])
                and has_word(text_lower,
                             ["check", "find", "what", "karo",
                              "batao", "cheapest", "cheaper"])))
        _live_news = not _src_files and (
            (has_word(text_lower, ["news", "briefing"])
             and has_word(text_lower,
                          ["latest", "today", "aaj", "sources",
                           "briefing", "batao"]))
            or "बातमी" in text or "समाचार" in text
            or "खबर" in text)
        if (_live_compare or _live_news) and not has_word(
                text_lower, ["delete", "download", "upload"]) \
                and not re.search(
                    r"\b(?:this page|current page|on the page|"
                    r"from the page)\b", text_lower):
            caps.append((ToolCapability.SEARCH_WEB, positive,
                         f"Search: {positive}"))
            caps.append((ToolCapability.EXTRACT_WEB_CONTENT,
                         "results", "Extract relevant content"))
            caps.append((ToolCapability.GENERATE_TEXT, positive,
                         "Produce the result"))
            if _explicit_dest:
                caps.append((ToolCapability.CREATE_FILE, positive,
                             "Save to file"))
            if has_word(text_lower,
                        ["buy", "purchase", "order", "book",
                         "checkout", "pay"]) \
                    and not _research_shaped_early:
                # Researching the cheapest option is not
                # buying it: the purchase/booking half is
                # gated work with no generic capability, so
                # the plan stays honestly incomplete instead
                # of claiming the order done. A negated buy
                # ("do not buy") is already out of positive.
                self._decomposition_incomplete = True
            if needs_send:
                _live_send_cap = ToolCapability.SEND_EMAIL \
                    if has_word(text_lower,
                                ["email", "mail", "inbox"]) \
                    else ToolCapability.SEND_MESSAGE
                caps.append((_live_send_cap, "recipient",
                             "Deliver to recipient"))
            return caps

        # Source work the word-soup dropped or misrouted:
        # extract/list from a file (email addresses planned a
        # SEND), turn/convert a file into a deliverable
        # (filed the goal text, source unread), outline from
        # notes, spreadsheet clean/average (edited the source
        # or searched the web for its contents), code review
        # (.py was not a readable source), summarise+draft
        # (draft half vanished), and Hinglish/Marathi/
        # Devanagari frames of the same shapes. Read every
        # source first, generate from it, create only at an
        # explicit destination. Format conversion ("convert
        # notes.txt to notes.md"), merge/split/backup keep
        # their honest uncovered lane below.
        _format_convert = bool(re.search(
            r"\bconvert\s+(?:the\s+)?[\w-]+\.\w+\s+to\s+[\w-]+\."
            r"(?:txt|md|pdf|docx|xlsx|csv|pptx)\b", text_lower))
        _source_work = bool(_src_files) and not _format_convert \
            and not has_word(
                text_lower,
                ["download", "upload", "rename", "move",
                 "merge", "split", "backup"]) and (
            re.search(r"\b(?:extract|list|get)\b[^.]*"
                      r"\b(?:from|in)\b[^.]*\.\w+\b", text_lower)
            or re.search(r"\b(?:turn|convert)\b.*?\binto\b",
                         text_lower)
            or re.search(r"\boutline\b.*?\bfrom\b", text_lower)
            or re.search(r"\b(?:clean|clean up|dedupe|"
                         r"deduplicate)\b", text_lower)
            or (re.search(r"\bsort\b", text_lower)
                and _explicit_dest)
            or re.search(r"\b(?:average|mean)\b[^.]*"
                         r"\b(?:in|from|of)\b[^.]*\.\w+\b",
                         text_lower)
            or has_word(text_lower, ["review", "explain"])
            or (re.search(r"\bwhat does\b[^.]*\.\w+\s+do\b",
                          text_lower) and _code_files)
            or (has_word(text_lower, ["draft"])
                and has_word(text_lower, ["reply"]))
            # Questions/quiz/plan ABOUT a named source read
            # it first ("quiz me from biology.txt", "which
            # tasks in tasks.txt are overdue", "what is
            # pending in tasks.txt" web-searched the file's
            # contents; "plan dinner from ingredients.txt"
            # was verify-only; Indic total/biggest questions
            # likewise). Fixing code INTO a new file reads
            # the source and creates the destination, never
            # files the goal text or overwrites the source.
            or re.search(r"\b(?:quiz|test)\s+me\b"
                         r"|\bask\b[^.]*\bquestions?\b",
                         text_lower)
            or re.search(
                r"\b(?:which|what|who|when|where|how many|"
                r"how much)\b[^.]*\b(?:in|from)\b[^.]*\.\w+\b",
                text_lower)
            or re.search(
                r"\b(?:plan|suggest|recommend)\b[^.]*"
                r"\b(?:from|using)\b[^.]*\.\w+\b", text_lower)
            or re.search(
                r"\.\w+\b[^.]*\b(?:sabse|kitna|kitni|kiti|"
                r"sarvat|batao|sang)\b"
                r"|\b(?:sabse|sarvat)\b[^.]*\.\w+\b",
                text_lower)
            or (_code_files and _explicit_dest and has_word(
                text_lower, ["fix", "debug", "correct"]))
            or re.search(
                r"\b(?:padho|banao|nikalo|varun|banav|"
                r"abhyasacha)\b", text_lower)
            or any(w in text for w in
                   ("वाच", "काढ", "मधून", "सेव्ह", "सारांश")))
        if _source_work and not (
                has_word(text_lower, ["delete"])
                and not _explicit_dest):
            for _each in _src_files[:4]:
                caps.append((ToolCapability.READ_FILE, _each,
                             "Read the local file"))
            caps.append((ToolCapability.GENERATE_TEXT, positive,
                         "Produce the result"))
            if _explicit_dest:
                caps.append((ToolCapability.CREATE_FILE, positive,
                             "Save to file"))
            if re.search(
                    r"\b(?:run|chalao|chalav|execute)\b[^.]*"
                    r"\btests?\b|\btests?\b[^.]*"
                    r"\b(?:run|chalao|chalav)\b",
                    text_lower):
                # A run-tests clause is execution, not
                # produced text (crazy138): honestly
                # incomplete, never dropped as done.
                self._decomposition_incomplete = True
            if needs_send and _compound_send:
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient", "Deliver to recipient"))
            return caps

        # Current-page work reads the page already open: it
        # is never a fresh web search, and saving its table
        # is read + produce + create, never create alone
        # (which filed the goal text as if it were the table).
        if re.search(r"\b(?:this page|this webpage|this web "
                     r"page|current page|on the page|from the "
                     r"page)\b", text_lower) \
                and (not _research_shaped_early or re.match(
                    r"\s*(?:compare|summarize|summarise|"
                    r"extract)\b", text_lower)) \
                and not has_word(
                    text_lower,
                    ["click", "type", "fill", "submit", "download",
                     "screenshot", "book", "buy", "pay"]):
            caps.append((ToolCapability.READ_DOM, positive,
                         "Read the current page"))
            _page_save = has_word(
                text_lower, ["save", "export", "extract", "copy"]) \
                and (_file_m or has_word(
                    text_lower, ["table", "csv", "file"]))
            if _page_save or has_word(
                    text_lower,
                    ["find", "tell", "cheapest", "compare",
                     "extract", "summarise", "summarize",
                     "price", "prices", "table"]):
                caps.append((ToolCapability.GENERATE_TEXT,
                             positive, "Produce the result"))
            if _page_save:
                caps.append((ToolCapability.CREATE_FILE, positive,
                             "Save to file"))
            if needs_send and has_word(
                    text_lower, ["send", "email", "message"]):
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient", "Deliver to recipient"))
            return caps

        # A weather check is a live-info search, not a
        # verify-only shrug ("what is the weather" already
        # searched; "check the weather" did not).
        if (has_word(text_lower,
                     ["weather", "barish", "baarish",
                      "mausam"])
                or any(w in text for w in
                       ("पाऊस", "बारिश", "मौसम"))) \
                and not _research_shaped_early \
                and has_word(
                    text_lower,
                    ["check", "what", "how", "forecast",
                     "tomorrow", "today", "tell", "hogi",
                     "kya", "karo", "kal", "aaj", "udya"]):
            return [(ToolCapability.SEARCH_WEB, positive,
                     f"Search: {positive}"),
                    (ToolCapability.EXTRACT_WEB_CONTENT,
                     "results", "Extract relevant content")]

        # Named-source transform: the deliverable is made
        # FROM a file on this machine ("draft an email from
        # notes.txt", "calculate the total from expenses.csv",
        # "create a spreadsheet from receipts.txt"). Reading
        # the source is step one; generating from the goal
        # text alone invented the contents. A draft is not a
        # send, however the noun "email" is phrased.
        _source_transform = bool(_file_m) and (
            re.search(
                r"\b(?:draft|compose|write|create|make|generate|"
                r"build|prepare)\b[^.]*\b(?:from|based on|using)\b"
                r"[^.]*\." + r"(?:txt|md|pdf|docx|xlsx|csv|pptx|"
                r"log|json)\b", text_lower)
            or re.search(
                r"\b(?:calculate|compute|verify|check|analyse|"
                r"analyze)\b[^.]*\b(?:total|totals|sum|spending|"
                r"expenses|category|in|from|of)\b[^.]*\."
                r"(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json)\b",
                text_lower)
            or (has_word(text_lower, ["read", "open"]) and
                has_word(text_lower,
                         ["draft", "compose", "calculate",
                          "compute", "verify", "analyse",
                          "analyze"])))
        if _source_transform and not has_word(
                text_lower, ["delete", "download", "upload",
                             "rename", "move"]):
            # Every named source is read ("from resume.txt
            # and job.txt" read one and filed over the
            # other); only an explicit save destination is
            # created, never a second source.
            _sources = [f for f in _all_files
                        if f.lower() != _explicit_dest.lower()]
            if _sources:
                for _each in _sources[:4]:
                    caps.append((ToolCapability.READ_FILE, _each,
                                 "Read the local file"))
            else:
                caps.append((ToolCapability.READ_FILE, _file_name,
                             "Read the local file"))
            caps.append((ToolCapability.GENERATE_TEXT, positive,
                         "Produce the result"))
            _dest = _explicit_dest
            _deliverable = has_word(
                text_lower,
                ["spreadsheet", "presentation", "chart",
                 "report", "document", "table", "list"])
            if _dest or (_deliverable and has_word(
                    text_lower,
                    ["create", "make", "generate", "build",
                     "save", "export"])) or _save_shape:
                caps.append((ToolCapability.CREATE_FILE, positive,
                             "Save to file"))
                if has_word(text_lower,
                            ["presentation", "chart"]) \
                        and not re.search(
                            r"\.(?:csv|md|txt)$", _dest,
                            re.IGNORECASE):
                    # A text file is not a deck/chart: the
                    # format half is uncovered.
                    self._decomposition_incomplete = True
            return caps
        # Named-file read/transform shapes with no web half:
        # rewrite/rephrase/paraphrase reads, regenerates and
        # edits the file (like fix-grammar); diff/compare of
        # two named files reads both and reports (compare
        # generated prose about files it never read, diff
        # was verify-only); first/last-line and head/tail
        # read a slice of the named file.  A send clause
        # keeps its send step.
        if _file_m and not has_word(
                text_lower, ["delete", "download", "upload"]):
            _two_files = len(re.findall(
                r"\b[\w-]+\.(?:txt|md|pdf|docx|xlsx|"
                r"csv|pptx|log|json)\b", positive,
                re.IGNORECASE)) >= 2
            _rewrite = has_word(
                text_lower,
                ["rewrite", "rephrase", "paraphrase"])
            _compare_files = _two_files and has_word(
                text_lower, ["diff", "compare", "comparison"])
            _line_slice = bool(re.search(
                r"\b(?:first|last)\s+line\b", text_lower)) \
                or bool(re.match(
                    r"\s*(?:head|tail)\b", text_lower))
            if _rewrite or _compare_files or _line_slice:
                if _compare_files and len(_all_files) >= 2:
                    # Comparing two documents reads BOTH: the
                    # second file was never opened and the
                    # comparison was invented from one side.
                    # An explicit save destination is not a
                    # third source ("save differences to
                    # diff.md" read diff.md and never created
                    # it).
                    for _each in [f for f in _all_files
                                  if f.lower()
                                  != _explicit_dest.lower()][:4]:
                        caps.append((ToolCapability.READ_FILE,
                                     _each,
                                     "Read the local file"))
                else:
                    caps.append((ToolCapability.READ_FILE,
                                 _file_name,
                                 "Read the local file"))
                if _rewrite or _compare_files:
                    caps.append((ToolCapability.GENERATE_TEXT,
                                 positive,
                                 "Produce the result"))
                if _rewrite and _explicit_dest and \
                        _explicit_dest.lower() != \
                        _file_name.lower():
                    # Rewrite INTO a new file creates that
                    # file; editing the source in place
                    # destroyed the original and the named
                    # destination never appeared.
                    caps.append((ToolCapability.CREATE_FILE,
                                 positive, "Save to file"))
                elif _rewrite:
                    caps.append((ToolCapability.EDIT_FILE,
                                 _file_name,
                                 "Edit the requested file"))
                if _compare_files and _explicit_dest:
                    caps.append((ToolCapability.CREATE_FILE,
                                 positive, "Save to file"))
                if needs_send:
                    caps.append((ToolCapability.SEND_MESSAGE,
                                 "recipient",
                                 "Deliver to recipient"))
                return caps
        # Searching THIS machine for a file is not reading
        # it and never a web search ("find report.pdf on my
        # computer" read a file it had not located yet).
        # Device word is exact: "search for laptops" is a
        # web topic, not this laptop.
        _device_search = has_word(
            text_lower, ["search", "find", "look for"]) and \
            re.search(r"\b(?:laptop|computer|pc|desktop|"
                      r"device)\b", text_lower) and not has_word(
            text_lower, ["web", "online", "google",
                         "internet"])
        # Searching INSIDE a named file ("search for rent
        # in notes.txt") is a local read of that file, never
        # a web search and never verify-only; searching FOR
        # the file itself keeps the device-search shape.
        _search_in_file = bool(_file_m) and has_word(
            text_lower, ["search", "look for", "look"]) and \
            re.search(r"\bin\s+(?:the\s+)?"
                      + re.escape(
                          _file_m.group(1).strip().lower()
                          .rsplit(None, 1)[-1])
                      + r"\b", text_lower)
        if _file_m and not _save_shape and not _device_search \
                and (_search_in_file or has_word(
                text_lower,
                ["read", "open", "find", "summarise",
                 "summarize", "show", "translate", "count",
                 "vach", "padho",
                 # Spell-checking a named file reads it and
                 # reports, never a web search and never
                 # verify-only ("spell check notes.txt").
                 # Grammar-check / proofread is the same
                 # read-and-report shape.
                 "spell", "spelling", "grammar",
                 "proofread"])
                # Counting inside a named file is a local
                # read ("how many lines in notes.txt"
                # searched the web for the sentence).
                or re.search(
                    r"\bhow many\s+(?:lines|words|pages|"
                    r"characters)\b", text_lower)) \
                and not has_word(
                text_lower, ["create", "write", "type",
                             "typing", "delete", "rename",
                             "move",
                             # Download+open is not a local
                             # read: the download step vanished
                             # and the plan claimed complete.
                             "download", "copy"]) \
                and not (has_word(text_lower, ["save"])
                         and not has_word(
                             text_lower,
                             ["summarise", "summarize",
                              "summary", "translate",
                              "explain"])):
            caps.append((ToolCapability.READ_FILE,
                         _file_name,
                         "Read the local file"))
            if has_word(text_lower,
                        ["summarise", "summarize", "summary"]):
                caps.append((ToolCapability.SUMMARIZE,
                             _file_name,
                             "Summarise the file"))
            if has_word(text_lower, ["translate"]):
                # Translating a named file is read + produce
                # the translation, never verify-only.
                caps.append((ToolCapability.GENERATE_TEXT,
                             positive,
                             "Translate the file content"))
            if has_word(text_lower, ["explain", "describe",
                                     "answer", "count", "spell",
                                     "spelling", "grammar",
                                     "proofread"]) \
                    or "tell me" in text_lower \
                    or re.search(
                        r"\bhow many\s+(?:lines|words|pages|"
                        r"characters)\b", text_lower):
                # Read + explain/answer/count is read +
                # produce the answer, never read-only
                # complete ("read notes.txt and answer my
                # question" claimed done after the read).
                caps.append((ToolCapability.GENERATE_TEXT,
                             positive,
                             "Explain the file content"))
            if has_word(text_lower, ["fix", "correct",
                                     "replace"]):
                # Open + fix spelling / find-and-replace
                # edits the file; the edit half vanished
                # and read claimed done.
                caps.append((ToolCapability.EDIT_FILE,
                             _file_name,
                             "Fix the requested file"))
            if has_word(text_lower, ["save"]) and has_word(
                    text_lower,
                    ["summarise", "summarize", "summary",
                     "translate", "explain"]):
                # Summarize/translate + save is read +
                # produce + create; save excluded the whole
                # file branch and only generate+create ran.
                caps.append((ToolCapability.CREATE_FILE,
                             positive, "Save to file"))
            elif has_word(text_lower, ["save"]):
                # Read + save with nothing produced is a
                # copy shape with no generic capability.
                self._decomposition_incomplete = True
            return caps
        # Named code file read/fix/edit (crazy138): fixing a
        # bug plans read-then-edit of the exact file (editing
        # source never read is invention), reading/opening it
        # is READ_FILE not an app/URL, and a run-tests clause
        # has no exact command here so it stays honestly
        # incomplete instead of vanishing as done.
        if _code_files and not has_word(
                text_lower, ["create", "write", "generate",
                             "delete", "download", "upload",
                             "chrome", "browser", "website"]) \
                and has_word(
                    text_lower,
                    ["read", "open", "padho", "vach", "show",
                     "fix", "edit", "debug", "correct",
                     "update", "modify"]):
            _code_name = _code_files[0]
            caps.append((ToolCapability.READ_FILE, _code_name,
                         "Read the source file"))
            if has_word(text_lower,
                        ["fix", "edit", "debug", "correct",
                         "update", "modify"]):
                caps.append((ToolCapability.EDIT_FILE,
                             _code_name,
                             "Edit the requested file"))
            if re.search(
                    r"\b(?:run|chalao|chalav|execute)\b[^.]*"
                    r"\btests?\b|\btests?\b[^.]*"
                    r"\b(?:run|chalao|chalav)\b",
                    text_lower):
                self._decomposition_incomplete = True
            if needs_send:
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient",
                             "Deliver to recipient"))
            return caps
        # In-file transforms edit the named file in place:
        # "remove/delete duplicate lines from notes.txt"
        # planned DELETE_FILE (the whole file!) and "sort/
        # reverse lines in notes.txt" was verify-only.  The
        # object is lines/content inside the file, never
        # the file itself ("delete notes.txt" stays delete).
        _edit_file_m = _file_m or re.search(
            r"\b([\w][\w ._-]*\.(?:py|js|ts|java|c|cpp|"
            r"html|css|json|yaml|yml|toml))\b",
            positive, re.IGNORECASE)
        if _edit_file_m and (re.search(
                r"\b(?:format|indent|beautify)\b"
                r"|\b(?:remove|delete|drop)\s+"
                r"(?:the\s+)?(?:duplicate|duplicated|empty|"
                r"blank)\b"
                r"|\b(?:sort|reverse|shuffle|dedupe|"
                r"deduplicate)\b[^.]*\blines?\b"
                r"|\blines?\b[^.]*\b(?:sort|reverse|"
                r"alphabetically)\b"
                # Prepend / case / whitespace transforms edit
                # the named file in place like append does
                # ("prepend hello to notes.txt", "uppercase
                # notes.txt", "trim whitespace in notes.txt"
                # were verify-only incomplete).
                r"|\b(?:prepend|uppercase|lowercase|"
                r"titlecase|capitalise|capitalize)\b"
                # Bare reverse/trim of the named file and
                # line-numbering edit it in place like
                # sort-lines ("reverse notes.txt", "trim
                # notes.txt", "number lines in notes.txt"
                # were verify-only incomplete).
                r"|\b(?:reverse|trim)\b"
                r"|\bnumber\s+(?:the\s+)?lines?\b"
                r"|\badd\s+line\s+numbers?\b"
                r"|\btrim\b[^.]*\b(?:whitespace|spaces?)\b"
                r"|\bremove\s+(?:extra|trailing|leading)\s+"
                r"(?:spaces?|whitespace)\b"
                r"|\bconvert\b[^.]*\bto\s+(?:uppercase|"
                r"lowercase|titlecase)\b", text_lower)
                # Fixing/debugging a named code file in place
                # is EDIT_FILE ("fix app.py" was verify-only);
                # fix-to-a-new-file took the source lane above.
                or (_code_files and has_word(
                    text_lower, ["fix"]))):
            caps.append((ToolCapability.EDIT_FILE,
                         _named_file(_edit_file_m.group(1)),
                         "Edit the requested file in place"))
            if needs_send:
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient", "Deliver to recipient"))
            return caps
        # File-operation shapes: move/rename IS MOVE_FILE;
        # copy and create-folder have no generic capability
        # and must say incomplete -- all three fell through
        # to GENERATE_TEXT (the filename's document noun /
        # "create") and claimed a complete plan to write
        # prose instead of touching the file.
        # Hinglish rename/move is the same MOVE_FILE:
        # "notes.txt ka naam final.txt karo", "notes.txt
        # ko final.txt naam do", "notes.txt documents
        # folder mein daalo/bhejo" were verify-only.  The
        # naam shape needs two named files; the folder
        # shape needs a folder destination, so sending a
        # file to a person stays a send.
        _move_op = has_word(text_lower, ["move", "rename"]) or (
            bool(_file_m) and (
                (has_word(text_lower, ["naam"]) and len(
                    re.findall(
                        r"\b[\w-]+\.(?:txt|md|pdf|docx|xlsx|"
                        r"csv|pptx|log|json)\b", positive,
                        re.IGNORECASE)) >= 2)
                or re.search(
                    r"\b(?:folder|documents?|downloads?|"
                    r"desktop)\b[^.]*\b(?:mein|me|mai)\b"
                    r"[^.]*\b(?:daalo|dalo|daal|bhejo|"
                    r"bhej|rakho|rakh)\b"
                    r"|\b(?:mein|me|mai)\s+(?:daalo|dalo|"
                    r"bhejo|rakho)\b[^.]*\bfolder\b",
                    text_lower)))
        _copy_op = has_word(text_lower, ["copy"]) and (
            _file_m or has_word(
                text_lower, ["file", "folder", "document"]))
        _folder_op = has_word(
            text_lower, ["create", "make", "new"]) and has_word(
            text_lower, ["folder", "directory"])
        # Writing code ABOUT a file operation is content,
        # not the operation ("write a script to rename
        # files, save to rename.py" planned MOVE_FILE;
        # "write code to move files" likewise).
        if has_word(text_lower,
                    ["write", "create", "make", "build",
                     "generate"]) and has_word(
                text_lower,
                ["script", "code", "program", "function"]):
            _move_op = _copy_op = _folder_op = False
        if _move_op or _copy_op or _folder_op:
            if _move_op:
                caps.append((ToolCapability.MOVE_FILE, positive,
                             "Move/rename the requested file"))
            if _copy_op or _folder_op:
                self._decomposition_incomplete = True
            if needs_send:
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient", "Deliver to recipient"))
            return caps or [(ToolCapability.VERIFY_GOAL, text,
                             "Verify goal completion")]
        # Edit/append a named file IS EDIT_FILE (the generic
        # capability exists); it fell through to verify-only
        # incomplete while create/read/move all planned.
        if _file_m and (has_word(
                text_lower, ["edit", "append", "update",
                             "modify", "fix", "correct",
                             "replace"]) or (
                has_word(text_lower, ["add"])
                and re.search(r"\bto\s+(?:the\s+)?"
                              + re.escape(
                                  _file_name),
                              positive, re.IGNORECASE))):
            caps.append((ToolCapability.EDIT_FILE,
                         _file_name,
                         "Edit the requested file"))
            if needs_send:
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient", "Deliver to recipient"))
            return caps
        # Type-in-app shape: open the app, type, save --
        # never NAVIGATE_URL to "notepad type hello...".
        if has_word(text_lower, ["type", "typing"]) and has_word(
                text_lower,
                ["notepad", "editor", "word", "document",
                 "file", "window", "app"]):
            _app_m = re.search(
                r"\b(notepad|editor|word|excel|paint|"
                r"calculator|terminal|settings)\b", text_lower)
            if _app_m:
                caps.append((ToolCapability.OPEN_APPLICATION,
                             _app_m.group(1),
                             f"Open {_app_m.group(1)}"))
            caps.append((ToolCapability.TYPE_TEXT, positive,
                         "Type the requested text"))
            if has_word(text_lower, ["save"]):
                caps.append((ToolCapability.CREATE_FILE, text,
                             "Save to file"))
            return caps
        # positive_text drops conjunctions, so split the raw
        # goal; a prohibition anywhere keeps it out of this
        # fast shape entirely.
        _multi = re.match(
            r"^(?:open|launch|start)\s+(.+)$",
            text.strip().lower()) if not re.search(
                r"\b(?:do not|don't|never|mat)\b",
                text.lower()) else None
        if _multi:
            _parts = [p.strip() for p in re.split(
                r"\s*,\s*(?:and\s+)?|\s+and\s+",
                _multi.group(1)) if p.strip()]
            _known_apps = {
                "chrome", "spotify", "notepad", "settings",
                "terminal", "explorer", "file explorer",
                "calculator", "paint", "word", "excel",
                "vscode", "code", "edge", "firefox", "vlc",
                "task manager", "rustyfiles"}
            if len(_parts) >= 2 and all(
                    p in _known_apps for p in _parts):
                return [(ToolCapability.OPEN_APPLICATION, p,
                         f"Open {p}") for p in _parts]
        if has_word(text_lower, ["settings"]) and has_word(
                text_lower,
                ["turn on", "turn off", "enable", "disable",
                 "toggle", "switch on", "switch off"]):
            # No generic settings-toggle capability: open
            # Settings and mark the toggle half uncovered.
            self._decomposition_incomplete = True
            return [(ToolCapability.OPEN_APPLICATION,
                     "settings", "Open Settings")]
        # positive_text drops conjunctions ("open terminal and
        # run X" -> "open terminal run X"), so the "and" is
        # optional here; Hinglish/Marathi run frames ("terminal
        # me git status chalao", "git status terminal me
        # chalao") name the same exact command. A prohibition
        # anywhere keeps the shape out entirely.
        _run_m = None if re.search(
            r"\b(?:do not|don't|never|mat|nahi chalana)\b",
            text.lower()) else (
            re.match(
                r"^(?:open\s+terminal\s+(?:and\s+)?)?run\s+(.+?)"
                r"(?:\s+in\s+(?:the\s+)?terminal)?$",
                positive.strip(), re.IGNORECASE) or re.match(
                r"^(?:in\s+(?:the\s+)?terminal\s*,?\s*)run\s+(.+)$",
                positive.strip(), re.IGNORECASE) or re.match(
                r"^terminal\s+(?:me|mein|madhe|par)\s+(.+?)\s+"
                r"(?:chalao|chala\s+do|chalav|run\s+karo|karo)$",
                positive.strip(), re.IGNORECASE) or re.match(
                r"^(.+?)\s+terminal\s+(?:me|mein|madhe)\s+"
                r"(?:chalao|chala\s+do|chalav|run\s+karo)$",
                positive.strip(), re.IGNORECASE))
        if _run_m and has_word(text_lower, ["terminal"]):
            _target = _run_m.group(1).strip()
            # Exactness (crazy116): positive_text drops
            # conjunctions, so a compound goal ("run git status
            # in terminal and message mumma hi") merged the
            # second clause into the command target, and a
            # chaining shape ("run git status; rm x in
            # terminal") merged the chained command into it.
            # A command target is exact or the plan is honestly
            # incomplete -- never a merged approximation.
            _raw = text.strip()
            _unquoted = re.sub(r"'[^']*'|\"[^\"]*\"", " ", _raw)
            if re.search(r"[;|><]|&&|\$\(|`", _unquoted):
                self._decomposition_incomplete = True
                return [(ToolCapability.VERIFY_GOAL, text,
                         "Verify goal completion")]
            _second = re.match(
                r"^(?:open\s+terminal\s+(?:and\s+)?)?run\s+(.+?)"
                r"(?:\s+in\s+(?:the\s+)?terminal)?"
                r"\s+(?:and|aur|then|phir|ani|mag)\s+",
                _raw, re.IGNORECASE) or re.match(
                # Hinglish frame (crazy138): "terminal me git
                # status chalao aur file delete karo" merged
                # the object-first delete clause into the
                # command target and claimed complete. The
                # first command ends at its chalao; the rest
                # is a second clause, honestly incomplete.
                r"^terminal\s+(?:me|mein|madhe|par)\s+(.+?)\s+"
                r"(?:chalao|chala\s+do|chalav|run\s+karo)\s+"
                r"(?:and|aur|then|phir|ani|mag)\s+",
                _raw, re.IGNORECASE) or re.match(
                r"^(.+?)\s+terminal\s+(?:me|mein|madhe)\s+"
                r"(?:chalao|chala\s+do|chalav|run\s+karo)\s+"
                r"(?:and|aur|then|phir|ani|mag)\s+",
                _raw, re.IGNORECASE)
            if _second:
                self._decomposition_incomplete = True
                return [(ToolCapability.RUN_COMMAND,
                         _second.group(1).strip(),
                         "Run command in terminal")]
            if re.search(
                    r"\s+(?:and|aur|then|phir|ani|mag)\s+"
                    r"(?:\S+\s+){0,3}?"
                    r"(?:message|send|run|delete|email|forward|"
                    r"upload|post|pay|call|bhejo|bhej|open|play|"
                    r"chalao|tests?|hatao|mitao|transfer)\b",
                    re.sub(r"^open\s+terminal\s+and\s+", "",
                           _raw, flags=re.IGNORECASE),
                    re.IGNORECASE) or re.search(
                    r"\b(?:chalao|karo|aur|phir)\b", _target,
                    re.IGNORECASE):
                # A second clause the exact extraction could
                # not separate: do not emit the merged target.
                self._decomposition_incomplete = True
                return [(ToolCapability.VERIFY_GOAL, text,
                         "Verify goal completion")]
            return [(ToolCapability.RUN_COMMAND,
                     _target,
                     "Run command in terminal")]

        # Local shapes the word-soup misroutes to the web:
        # "search files for report" is not a web search,
        # "open downloads folder" downloads nothing, and
        # "open spotify and play X" is an app launch plus an
        # uncovered play step, not a URL navigation.
        # Local only when the file/folder is the search
        # OBJECT ("search files for X", "search for
        # report.pdf"), not when a file word is merely the
        # save destination of a web gather ("search for
        # jazz, then save it to notes.txt" is gather +
        # synthesis + create, never a local file search).
        _local_search = _device_search or (
            bool(re.search(
                r"\b(?:search|find|look for)\s+"
                r"(?:in\s+|for\s+)?(?:the\s+|my\s+|a\s+|an\s+)?"
                r"(?:files?|folders?|downloads?|documents?)\b"
                r"|\b(?:search|find|look for)\s+"
                r"(?:in\s+)?(?:the\s+|my\s+|a\s+|an\s+)?"
                r"(?:[\w_-]+\s+){0,2}[\w_-]+"
                r"\.(?:txt|md|pdf|docx|xlsx|"
                r"csv|pptx|log|json)\b"
                r"|\b(?:search|find|look)\s+in\s+"
                r"(?:the\s+|my\s+)?(?:downloads?|documents?|"
                r"folders?)\b", text_lower))
            and not has_word(
                text_lower, ["web", "online", "google",
                             "internet"]))
        _downloads_folder = bool(re.search(
            r"\bdownloads?\s+folder\b", text_lower))
        _app_open = re.match(
            r"^(?:open|launch|start)\s+"
            r"(spotify|notepad|vlc|paint|word|excel|"
            r"calculator|settings|terminal|rustyfiles|"
            r"task manager|chrome|edge|firefox|explorer|"
            r"file explorer|vscode|code)\b(.*)$", text_lower)
        if _local_search or _downloads_folder:
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        if _app_open and has_word(
                _app_open.group(2),
                ["play", "search", "type", "write", "send"]):
            # Browser + search clause is a web search with
            # its query, not an uncovered half ("open
            # chrome and search for laptops").
            _search_q = re.search(
                r"\b(?:search|look)(?:\s+for)?\s+(.+)$",
                _app_open.group(2).strip())
            if _app_open.group(1) in (
                    "chrome", "edge", "firefox") \
                    and _search_q:
                return [(ToolCapability.SEARCH_WEB,
                         _search_q.group(1).strip(" ."),
                         "Search the web")]
            self._decomposition_incomplete = True
            return [(ToolCapability.OPEN_APPLICATION,
                     _app_open.group(1),
                     f"Open {_app_open.group(1)}")]
        # Plain "open <known app>" is an app launch, never a
        # URL navigation to the app's name ("open spotify"
        # navigated to "spotify"); sites/domains keep
        # NAVIGATE_URL below, and browsers keep their pinned
        # navigate shape ("open chrome" -> browser.navigate).
        # Trailing content that is not a covered verb keeps
        # the generic path.
        if _app_open and _app_open.group(1) not in (
                "chrome", "edge", "firefox") and not \
                _app_open.group(2).strip(" ."):
            return [(ToolCapability.OPEN_APPLICATION,
                     _app_open.group(1),
                     f"Open {_app_open.group(1)}")]
        # Local-state questions are about THIS machine, never
        # a web search ("what is my ip address" searched the
        # web; "what is on my screen" likewise).  Screen and
        # process state have generic capabilities; battery /
        # storage / ip have none, so say incomplete.
        if not re.search(r"\bhow to\b", text_lower):
            # The local clock/calendar is this machine's
            # state, never a web search ("what time is it"
            # and "what is todays date" searched the web
            # for the sentence); no generic clock capability
            # exists, so say incomplete.  A named place or
            # event keeps its web lane.
            if re.fullmatch(
                    r"(?:what(?:'s| is)?\s+(?:the\s+)?"
                    r"(?:time(?:\s+is\s+it)?|date(?:\s+is\s+it)?"
                    r"(?:\s+today)?|today'?s\s+date)"
                    r"|current\s+(?:time|date)"
                    r"|today'?s\s+date|time|date)\??",
                    text_lower.strip()):
                self._decomposition_incomplete = True
                return [(ToolCapability.VERIFY_GOAL, text,
                         "Verify goal completion")]
            if has_word(text_lower, ["screen"]) and has_word(
                    text_lower, ["read", "describe", "show",
                                 "what", "check", "see"]):
                return [(ToolCapability.READ_SCREEN, "screen",
                         "Read the screen")]
            if has_word(text_lower, ["process", "processes",
                                     "running"]) and has_word(
                    text_lower, ["show", "list", "check",
                                 "which", "what", "is", "are"]):
                return [(ToolCapability.CHECK_PROCESS,
                         positive, "Check running processes")]
            # Open apps/windows are this machine's process
            # state, never a web search ("what apps are
            # open" / "what windows are open" searched).
            if has_word(text_lower,
                        ["apps", "applications", "windows",
                         "programs"]) and has_word(
                    text_lower, ["open", "running"]) and \
                    has_word(text_lower,
                             ["show", "list", "check",
                              "which", "what", "are"]):
                return [(ToolCapability.CHECK_PROCESS,
                         positive, "Check running processes")]
            if re.search(
                    r"\b(?:battery|storage|disk(?: space)?|"
                    r"space (?:left|free) on (?:the )?disk|"
                    r"ip address|my ip|cpu usage|ram usage|"
                    r"memory usage|"
                    # Free/used ram or memory is this
                    # machine's state, never a web query
                    # ("how much ram is free" searched).
                    r"(?:ram|memory)\b[^.]*\b(?:free|used|"
                    r"available|left)|"
                    r"(?:free|available)\s+(?:ram|memory)|"
                    # Connected wifi/ssid is this machine's
                    # network state ("what is my wifi name"
                    # searched the web for the sentence).
                    r"(?:my\s+)?(?:wi-?fi|ssid|network)\s+"
                    r"(?:name|ssid))\b",
                    text_lower) and \
                    has_word(text_lower,
                             ["check", "what", "how", "show",
                              "is", "percentage", "free"]):
                self._decomposition_incomplete = True
                return [(ToolCapability.VERIFY_GOAL, text,
                         "Verify goal completion")]
        # Direct interaction shapes have generic capabilities
        # (switch/scroll/click/type); they fell through to
        # verify-only, and "type hello in the search box"
        # planned a web search for the sentence.
        _switch_m = re.match(
            r"^(?:switch to|bring)\s+(.+?)(?:\s+window)?"
            r"(?:\s+to (?:the )?front)?$", text_lower)
        if _switch_m and has_word(
                text_lower, ["switch", "front", "window"]):
            return [(ToolCapability.SWITCH_WINDOW,
                     _switch_m.group(1).strip(),
                     "Switch window")]
        if re.match(r"^scroll\s+(?:up|down|left|right)\b",
                    text_lower):
            return [(ToolCapability.SCROLL, positive,
                     "Scroll")]
        _click_m = re.match(
            r"^click\s+(?:on\s+)?(?:the\s+)?(.+)$", text_lower)
        if _click_m:
            return [(ToolCapability.CLICK_ELEMENT,
                     _click_m.group(1).strip(),
                     "Click the element")]
        if re.match(r"^type\s+.+\s+(?:in|into)\s+.+$",
                    text_lower):
            return [(ToolCapability.TYPE_TEXT, positive,
                     "Type the requested text")]
        # Searching INSIDE a named site ("search youtube
        # for X", "open youtube and search for X", "search
        # spotify for X") operates that site, never a web
        # search for the sentence.  A search engine named
        # as the surface ("search google for X") stays web.
        _site_search = re.search(
            r"\b(?:search|look|shodh|shodha|shodho)\b[^.]*"
            r"\b(?:youtube|spotify|"
            r"instagram|whatsapp|twitter|facebook|linkedin|"
            r"reddit|amazon|flipkart|gmail)\b"
            r"|\b(?:youtube|spotify|instagram|whatsapp|"
            r"twitter|facebook|linkedin|reddit|amazon|"
            r"flipkart|gmail)\b[^.]*"
            r"\b(?:search|look|shodh|shodha|shodho)\b",
            text_lower)
        if _site_search and not _research_shaped_early \
                and not has_word(
                    text_lower, ["google", "web", "online",
                                 "internet"]):
            return [(ToolCapability.OPERATE_WEBSITE, text,
                     f"Operate website: {text[:60]}")]
        # WEBSITE INTERACTION takes priority over research: a goal that says "open
        # Instagram and log in" should OPERATE the site, not research "how to log in".
        # Words like "find" in "find the logout button" trigger needs_info, but the
        # intent is interaction, not information-gathering.
        has_interaction_verbs = has_word(text_lower,
            ["log in", "login", "sign in", "log out", "logout",
             "sign out", "post", "click", "fill", "submit", "compose",
             "reply", "follow", "like", "share", "subscribe",
             "unsubscribe", "delete", "settings", "profile", "menu",
             "dm", "read", "check", "view"])
        research_shaped = bool(re.match(
            r"\s*(?:research|compare|explain|write|draft|essay|"
            r"summarize|summarise|tell me|what|how|why|find out)\b",
            text_lower)) or "how to" in text_lower
        _site_named = has_word(
            text_lower,
            ["instagram", "youtube", "gmail", "whatsapp",
             "twitter", "facebook", "linkedin", "reddit"]) or \
            bool(re.search(r"\b[\w-]+\.(?:com|org|io|net|in)\b",
                           text_lower))
        if needs_nav and has_interaction_verbs and \
                _site_named and not research_shaped:
            caps.append((ToolCapability.OPERATE_WEBSITE, text, f"Operate website: {text[:60]}"))
        elif needs_info:
            # Search the TOPIC, not the whole instruction sentence.
            query = extract_search_query(positive)
            caps.append((ToolCapability.SEARCH_WEB, query, f"Search: {query}"))
            # Extracting results opens/downloads them: a
            # goal that prohibits opening or downloading
            # any result is search-only.  (Prohibiting
            # email/save is not prohibiting extraction:
            # "research laptops, do not email or save".)
            from friday.planner._constraints import (
                prohibited_text as _prohibited_text)
            if "open" not in prohibited_categories(text) \
                    and not has_word(
                        _prohibited_text(text).lower(),
                        ["download"]):
                caps.append((ToolCapability.EXTRACT_WEB_CONTENT, "results", "Extract relevant content"))
        elif needs_nav and not _research_shaped_early and not (
                # "download report.pdf and open it": the
                # open is of the downloaded file, never a
                # navigation to the whole sentence.
                re.search(r"\bdownload\b", text_lower)
                and _file_m):
            # Target is the requested part only: the full text
            # carries prohibitions ("do not reply or delete")
            # into the navigation target itself.  The parsed
            # target can carry the prohibition too ("open
            # instagram do not like anything" targeted that
            # whole tail); derive it from the positive text.
            _nav_target = goal.target or positive
            from friday.planner._constraints import (
                prohibited_text as _prohibited_nav)
            if _prohibited_nav(text) and (
                    _nav_target.lower() not in
                    positive.lower()):
                _nav_target = re.sub(
                    r"^(?:open|go to|navigate(?: to)?|visit)\s+",
                    "", positive.strip(),
                    flags=re.IGNORECASE) or positive
            caps.append((ToolCapability.NAVIGATE_URL, _nav_target, f"Navigate to {_nav_target or 'target'}"))
        _download = bool(re.search(
            r"\bdownload\b(?!\s+folder)", text_lower))
        _upload = bool(re.search(r"\bupload\b", text_lower))
        if _upload:
            caps.append((ToolCapability.UPLOAD_FILE,
                         positive, "Upload the requested file"))
        # File operations with no generic capability (print,
        # compress, convert, merge, split, backup...) are
        # uncovered work: incomplete, never GENERATE_TEXT
        # prose about the file claiming completion.
        _file_op_uncovered = has_word(
            text_lower,
            ["print", "compress", "zip", "unzip", "extract",
             "convert", "merge", "split", "backup", "sync",
             "resize", "rotate", "crop", "scan"]) and (
            _file_m or has_word(
                text_lower,
                ["file", "folder", "document", "archive",
                 "image", "photo", "photos", "pdf", "zip"]))
        if _file_op_uncovered:
            self._decomposition_incomplete = True
        if _download:
            # Downloading a named file is a download, never
            # content generation because the filename contains
            # a document noun ("report.pdf").
            caps.append((ToolCapability.DOWNLOAD_FILE,
                         positive, "Download the requested file"))
            if has_word(text_lower, ["open"]):
                # The open-after-download half has no
                # generic capability: say incomplete.
                self._decomposition_incomplete = True
        if needs_content and not _download and not _upload \
                and not _file_op_uncovered and not (
                _needs_delete and not _explicit_create):
            caps.append((ToolCapability.GENERATE_TEXT, text, "Produce content"))
        if needs_file and not _file_op_uncovered and not (
                _needs_delete and not _explicit_create):
            caps.append((ToolCapability.CREATE_FILE, text, "Save to file"))
        if _needs_delete:
            # A delete request must never come back as
            # generate+create (the opposite action).
            caps.append((ToolCapability.DELETE_FILE, text,
                         "Delete the requested file"))
        if needs_send:
            # The parsed target can carry the prohibition
            # itself ("report to mom do not attach file"):
            # a send target naming what NOT to do is not a
            # recipient.  Fall back to the positive "to X".
            _send_target = goal.target or "recipient"
            from friday.planner._constraints import (
                prohibited_text)
            _prohibited = prohibited_text(text).lower()
            if _prohibited and any(
                    w in _send_target.lower()
                    for w in ("do not", "don't", "never",
                              "attach", "delete")):
                _to_m = re.search(
                    r"\bto\s+([a-z][a-z ]*?)(?:\s+do\b|$)",
                    positive, re.IGNORECASE)
                _send_target = (_to_m.group(1).strip()
                                if _to_m else "recipient")
            # The channel is part of the task: email work
            # (send/reply/forward an email) is SEND_EMAIL,
            # not a generic message that could land in a
            # chat app instead of the mailbox.
            _send_cap = ToolCapability.SEND_EMAIL if has_word(
                text_lower, ["email", "emails", "mail", "inbox"]) \
                else ToolCapability.SEND_MESSAGE
            caps.append((_send_cap,
                         _send_target, "Deliver to recipient"))
        if _read_mail:
            # No generic inbox-read capability.
            self._decomposition_incomplete = True
        if has_word(text_lower, ["screenshot", "screen grab",
                                 "screen capture"]):
            # No capture capability in the generic set:
            # screenshot+send/save claimed complete with
            # only the send/save half planned.
            self._decomposition_incomplete = True

        # Consequential categories with no generic capability
        # (pay/call/run/post) are uncovered, not silently done:
        # the kept plan is incomplete.
        if _cats & {"payment", "call", "run", "post"} and not any(
                c[0] is ToolCapability.OPERATE_WEBSITE for c in caps):
            self._decomposition_incomplete = True

        if not caps:
            if has_word(text_lower,
                        ["open", "launch", "start", "run"]):
                caps.append((ToolCapability.OPEN_APPLICATION,
                             goal.target or text, text))
            else:
                # Unknown/unmatched goal: verify-only and
                # incomplete, never an invented app launch
                # named after the whole goal text.
                self._decomposition_incomplete = True
                caps.append((ToolCapability.VERIFY_GOAL, text,
                             "Verify goal completion"))

        return caps

    def _select_tool(
        self, capability: ToolCapability, env_state: Optional[EnvironmentState]
    ) -> Optional[Tool]:
        """Select the best tool for a capability given current environment."""
        if not self._registry:
            return None

        tools = self._registry.find_tools(capability)
        if not isinstance(tools, (list, tuple)) or not tools:
            return None
        # Stub (handler-less) rows never win over a real
        # implemented tool for the same capability.
        implemented = [t for t in tools
                       if callable(getattr(t, "handler", None))]
        if implemented:
            tools = implemented

        # If environment state available, prefer tools matching what's open
        if env_state and len(tools) > 1:
            # If browser is open, prefer browser tools
            if env_state.is_app_running("chrome") or env_state.is_app_running("msedge"):
                browser_tools = [t for t in tools if t.environment == "browser"]
                if browser_tools:
                    return browser_tools[0]

        return tools[0]  # Highest priority

    def _check_skippable(
        self,
        capability: ToolCapability,
        target: str,
        env_state: Optional[EnvironmentState],
    ) -> tuple:
        """Check if a step can be skipped because state already satisfies it.

        Returns (can_skip: bool, reason: str)
        """
        if not env_state or not isinstance(target, str) \
                or len(target.strip()) < 3:
            # An empty/short target substring-matches everything;
            # it proves nothing about existing state.
            return False, ""

        from friday.planner._constraints import has_word
        target_lower = target.lower()

        if capability == ToolCapability.OPEN_APPLICATION:
            known_apps = ["chrome", "firefox", "edge", "notepad",
                          "spotify", "explorer", "terminal", "word",
                          "excel", "vscode", "code"]
            for app in known_apps:
                # Word boundary: "decode"/"password" do not name
                # the Code/Word apps.
                if has_word(target_lower, [app]):
                    if env_state.is_app_running(app) is True \
                            or env_state.is_window_open(app) is True:
                        return True, f"{app} already running"
            if env_state.is_app_running(target) is True:
                return True, f"{target} already running"
            if env_state.is_window_open(target) is True:
                return True, f"Window for {target} already open"

        elif capability == ToolCapability.NAVIGATE_URL:
            if env_state.is_tab_open(target) is True:
                return True, f"Tab for {target} already open"

        elif capability == ToolCapability.SWITCH_WINDOW:
            _fg = getattr(env_state, "foreground_window", None)
            # Word boundary: "word" inside "Password Manager"
            # does not prove the Word window is foreground.
            if isinstance(_fg, str) and has_word(
                    _fg.lower(), [target_lower]):
                return True, f"{target} already in foreground"

        return False, ""

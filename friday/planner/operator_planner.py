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
        for cap, target, desc in capabilities_needed[:20]:
            target = redacted_bounded(str(target), 2000)
            desc = redacted_bounded(str(desc), 500)
            tool = self._select_tool(cap, env_state)
            can_skip, skip_reason = self._check_skippable(cap, target, env_state)

            step = OperatorStep(
                capability=cap,
                tool_name=tool.name if tool else "unknown",
                target=target,
                description=desc,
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
            categories_in, has_word, positive_text)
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
        _cats = categories_in(positive)
        _needs_delete = "delete" in _cats
        _explicit_create = has_word(
            text_lower, ["write", "create", "generate", "save",
                         "compose", "draft", "produce"])

        needs_info = has_word(text_lower,
                              ["research", "find", "search", "look up",
                               "what", "who", "how"])
        needs_content = has_word(text_lower,
                                 ["write", "create", "generate",
                                  "summary", "report", "compose",
                                  "draft", "spreadsheet", "table",
                                  "list", "compare", "comparison",
                                  "produce", "summarize", "summarise",
                                  "document", "paper", "cite",
                                  "citation", "essay", "brief"])
        needs_file = has_word(text_lower,
                              ["save", "file", "document",
                               "spreadsheet", "excel", "table"]) or \
            any(ext in text_lower for ext in
                [".txt", ".docx", ".md", ".csv", ".xlsx"])
        needs_send = has_word(text_lower,
                              ["email", "send", "message", "dm"])
        needs_nav = has_word(text_lower,
                             ["open", "go to", "navigate", "instagram",
                              "youtube", "gmail"])

        if needs_info and needs_file:
            needs_content = True

        # WEBSITE INTERACTION takes priority over research: a goal that says "open
        # Instagram and log in" should OPERATE the site, not research "how to log in".
        # Words like "find" in "find the logout button" trigger needs_info, but the
        # intent is interaction, not information-gathering.
        has_interaction_verbs = has_word(text_lower,
            ["log in", "login", "sign in", "log out", "logout",
             "sign out", "post", "click", "fill", "submit", "compose",
             "reply", "follow", "like", "share", "subscribe",
             "unsubscribe", "delete", "settings", "profile", "menu",
             "dm"])
        research_shaped = bool(re.match(
            r"\s*(?:research|compare|explain|write|draft|essay|"
            r"summarize|summarise|tell me|what|how|why|find out)\b",
            text_lower)) or "how to" in text_lower
        if needs_nav and has_interaction_verbs and not research_shaped:
            caps.append((ToolCapability.OPERATE_WEBSITE, text, f"Operate website: {text[:60]}"))
        elif needs_info:
            # Search the TOPIC, not the whole instruction sentence.
            query = extract_search_query(positive)
            caps.append((ToolCapability.SEARCH_WEB, query, f"Search: {query}"))
            caps.append((ToolCapability.EXTRACT_WEB_CONTENT, "results", "Extract relevant content"))
        elif needs_nav:
            caps.append((ToolCapability.NAVIGATE_URL, goal.target or text, f"Navigate to {goal.target or 'target'}"))
        if needs_content and not (_needs_delete
                                  and not _explicit_create):
            caps.append((ToolCapability.GENERATE_TEXT, text, "Produce content"))
        if needs_file and not (_needs_delete
                               and not _explicit_create):
            caps.append((ToolCapability.CREATE_FILE, text, "Save to file"))
        if _needs_delete:
            # A delete request must never come back as
            # generate+create (the opposite action).
            caps.append((ToolCapability.DELETE_FILE, text,
                         "Delete the requested file"))
        if needs_send:
            caps.append((ToolCapability.SEND_MESSAGE, goal.target or "recipient", "Deliver to recipient"))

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

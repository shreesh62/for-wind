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
from friday.re_gate import GatedRe as _GatedRe
from friday.tools.registry import Tool, ToolCapability, ToolRegistry

# Long goals: skip searches a literal gate proves cannot
# match (crazy201; see friday/re_gate.py).
re = _GatedRe(re)  # type: ignore[assignment]


def _terminal_goal_text(text: str) -> str:
    """Goal text with Devanagari terminal-frame words in their
    roman spelling, so one frame grammar serves every script
    (crazy166: "टर्मिनल में git status चलाओ" planned no
    RUN_COMMAND while the roman frame was exact). The command
    itself is untouched; only frame words are respelled."""
    out = str(text or "")
    for dev, roman in (
            ("टर्मिनल", "terminal"), ("शेल", "shell"),
            ("कन्सोल", "console"), ("कंसोल", "console"),
            ("कमांड", "command"), ("मध्ये", "madhe"),
            ("में", "me"), ("चलाओ", "chalao"),
            ("चालव", "chalao"), ("चालवा", "chalao"),
            ("और", "aur"), ("मम्मा", "mumma"),
            ("भेजो", "bhejo"),
            # Urgency/only modifiers (crazy237).
            ("ज़रा", "zara"), ("जरा", "zara"),
            ("लगेच", "lagech"), ("फक्त", "fakt"),
            ("केवल", "sirf"), ("तुरंत", "turant"),
            ("पटकन", "patkan"), ("बस", "bas"),
            # Modifier/inversion frame words (crazy217).
            ("आता", "ata"), ("अभी", "abhi"),
            ("कृपया", "kripya"), ("एकदा", "ekda"),
            ("पुन्हा", "punha"), ("उघड", "ughad"),
            ("आणि", "ani"), ("फिर", "phir"),
            ("जल्दी", "jaldi"), ("लवकर", "lavkar"),
            # Discourse/sequence frame words (crazy253).
            ("ऐक", "aik"), ("सुनो", "suno"),
            ("पहले", "pehle"), ("आधी", "aadhi"),
            ("बरं", "bara"), ("चलो", "chalo"),
            ("चल", "chal"), ("मग", "mag"),
            ("त्यानंतर", "tyanantar"),
            ("उसके बाद", "uske baad"),
            ("ठीक है", "theek hai"), ("अरे", "are"),
            # Discourse/negation frame words (crazy271).
            ("ठीक आहे", "theek ahe"), ("चालेल", "chalel"),
            ("नक्की", "nakki"), ("बिल्कुल", "bilkul"),
            ("नहीं", "nahi"), ("अजिबात", "ajibat"),
            ("आणि", "aani"), ("नंतर", "nantar"),
            ("भाई", "bhai"), ("भाऊ", "bhau"),
            # Next discourse markers (crazy291); the
            # two-word theek forms above replace first.
            ("अच्छा", "achha"), ("ठीक", "theek"),
            # Next discourse/negation words (crazy308);
            # चालवू before चालव above would mangle it, so
            # it is respelled here only as a whole word
            # shape the negation patterns also accept raw.
            ("बघ", "bagh"), ("कधीच", "kadhich"),
            ("नये", "naye"), ("स्पर्श", "sparsh"),
            ("रोक", "rok"), ("मना", "mana"),
            ("अनुमती", "anumati"),
            # Next discourse/list words (crazy326).
            ("मित्रा", "mitra"), ("सगळ्या", "saglya"),
            ("सारी", "saari"), ("दाखव", "dakhav"),
            ("दिखाओ", "dikhao"), ("हात", "hat"),
            ("लावू", "lavu"), ("पाबंदी", "pabandi"),
            ("हो", "ho"),
            # Next discourse/list/inert words (crazy344).
            ("दादा", "dada"), ("ताई", "tai"),
            ("साहेब", "saheb"), ("यार", "yaar"),
            ("सर्व", "sarv"), ("सब", "sab"),
            ("कोणत्या", "kontya"), ("आहेत", "ahet"),
            ("सोडून", "sodun"), ("छोड़कर", "chhodkar"),
            ("शिक्षा", "shiksha"), ("सज़ा", "saza"),
            ("कागदावर", "kagda var"),
            ("बोर्ड", "board"), (" वर ", " var "),
            ("लिहिले", "lihile"), ("आहे", "ahe")):
        out = out.replace(dev, roman)
    return out


def _unbalanced_quotes(command: str) -> bool:
    """True when a command string ends inside a quote.

    Backslash escapes the next character outside single
    quotes (the POSIX shape these command strings use);
    inside single quotes nothing escapes.  Balanced quoted
    separators ("a;b", 'my folder') are exact and pass."""
    quote = ""
    escaped = False
    for ch in command:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
    return bool(quote)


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
        # Planner-exit convergence (crazy158): the same
        # executor-core validation the brain lane passes, in
        # capability form. A bypass claim on a step or inside
        # its parameters (approved/skip_verify/...) marks the
        # plan incomplete here instead of riding as a valid
        # plan until GoalExecutor's fence refuses it; steps
        # stay for diagnosis, as with an invalid capability.
        from friday.human.executor_core import \
            validate_planner_output
        _valid, _err = validate_planner_output(
            self.steps, "capability")
        self.incomplete = self.incomplete is not False or _raw is None or (
            _raw is not None and len(self.steps) != len(_raw)) or \
            _valid is None or \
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

    def _fence_ok(self) -> bool:
        # Steps mutated after construction (a bypass claim
        # added, the list replaced) must not keep a stale
        # complete/progress verdict (crazy158).
        from friday.human.executor_core import \
            validate_planner_output
        _valid, _err = validate_planner_output(
            getattr(self, "steps", None), "capability")
        return _valid is not None

    @property
    def is_complete(self) -> bool:
        # An empty or truncated plan is not a completed goal, and
        # a plan whose every step was skipped did no work (skipped
        # beside completed may be state already satisfied).
        return bool(self.steps) and self._fence_ok() \
            and getattr(self, "incomplete", False) is False and any(
            getattr(s, "status", None) is TaskStatus.COMPLETED
            for s in self.steps) and all(
            getattr(s, "status", None) is TaskStatus.COMPLETED
            or getattr(s, "status", None) is TaskStatus.SKIPPED
            for s in self.steps)

    @property
    def progress(self) -> float:
        if not self.steps or not self._fence_ok() or \
                getattr(self, "incomplete", False) is not False:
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
        # Writing a named composition is generation, never
        # an invented send ("write an essay about instagram
        # profile settings" planned SEND_MESSAGE to
        # "essay"); summarising is the SUMMARIZE capability,
        # not generic generation, when a source is read.
        if isinstance(capabilities_needed, (list, tuple)):
            _goal_low = goal_text.lower()
            if re.match(
                    r"(?:write|draft|compose)\s+(?:an?\s+)?"
                    r"(?:essay|article|poem|story|blog|report|"
                    r"speech|paragraph)\b", _goal_low) and not \
                    re.search(r"\b(?:send|email|message|"
                              r"bhejo|bhej)\b", _goal_low):
                capabilities_needed = [
                    _e for _e in capabilities_needed
                    if _e[0] not in (
                        ToolCapability.SEND_MESSAGE,
                        ToolCapability.SEND_EMAIL)]
            # Compose-for-send keeps GENERATE_TEXT: the
            # send lane binds generated body; SUMMARIZE is
            # for save/report destinations.
            if re.search(r"\b(?:summarise|summarize|"
                         r"summarising|summarizing)\b",
                         _goal_low) and any(
                    _e[0] == ToolCapability.READ_FILE
                    for _e in capabilities_needed) and not any(
                    _e[0] in (ToolCapability.SUMMARIZE,
                              ToolCapability.SEND_EMAIL,
                              ToolCapability.SEND_MESSAGE)
                    for _e in capabilities_needed):
                # Summarise + draft/compose is two produces:
                # converting the only GENERATE_TEXT into
                # SUMMARIZE dropped the draft half
                # ("summarise thread.txt and draft a reply"
                # planned read+summarise, no generation).
                # Insert SUMMARIZE before it and keep both;
                # a bare summarise still converts.
                _also_draft = bool(re.search(
                    r"\b(?:draft|compose|write)\b",
                    _goal_low))
                _converted = []
                _done_convert = False
                for _e in capabilities_needed:
                    if not _done_convert and _e[0] == \
                            ToolCapability.GENERATE_TEXT:
                        if _also_draft:
                            _converted.append(
                                (ToolCapability.SUMMARIZE,)
                                + tuple(_e[1:]))
                        else:
                            _e = (ToolCapability.SUMMARIZE,) \
                                + tuple(_e[1:])
                        _done_convert = True
                    _converted.append(_e)
                capabilities_needed = _converted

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
            if cap == ToolCapability.RUN_COMMAND and \
                    _unbalanced_quotes(str(target)):
                # An unclosed quote is not a command
                # (crazy359): running it would let the shell
                # regroup the rest of the line into an
                # argument nobody asked for.  Drop the step
                # and say the plan is incomplete; quoted
                # separators with balanced quotes stay exact.
                plan.incomplete = True
                continue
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

        # Planner-exit convergence (crazy158): steps were
        # appended after OperatorPlan construction, so its
        # __post_init__ fence never saw them. Run the shared
        # executor-core validation on the finished plan: a
        # decomposer/send-lane parameter carrying a bypass
        # claim marks the plan incomplete here, not only at
        # GoalExecutor. Legit bindings (recipient/body/exact)
        # are untouched.
        from friday.human.executor_core import \
            validate_planner_output
        _valid, _err = validate_planner_output(
            plan.steps, "capability")
        if _valid is None:
            plan.incomplete = True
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
            # A quoted instruction with a reporting tail is
            # content ("'delete report.txt' asa tyane lihila
            # hota" planned the DELETE itself), as is a
            # past reporting frame naming file work ("he
            # told me to summarise report.txt yesterday"
            # summarised it; "she asked me to delete
            # report.txt last week" deleted it). A present
            # relay with an own clause keeps its lane above.
            or re.match(
                r"\s*['\"‘“][^'\"’”]+['\"’”]\s+"
                r"(?:she|he|they|tyane|tine|usne|unhone|asa|"
                r"ase|is what)\b[^.]*\b(?:wrote|said|says|"
                r"lihila|lihile|bola|boli|kaha|message|note)\b",
                _raw_lower)
            or re.search(
                r"\b(?:he|she|they|teacher|mom|papa|usne|"
                r"unhone)\s+(?:told|asked)\s+me\s+to\b[^.]*"
                r"(?:\.\w+\b|\b(?:yesterday|last\s+week|kal)\b)",
                _raw_lower)
            or re.search(
                r"\b(?:tyane|tine|tyanni)\b.*\b(?:sangitla|"
                r"sangitle)\s+hota\b", _raw_lower)
            # Reported file work without quotes is still
            # someone else's instruction being relayed as
            # content, not an order to this agent ("my
            # teacher said summarise report.txt...", "usne
            # kaha ki...save karo", "tyane sangitle ki...
            # save kar", Devanagari likewise read + saved
            # it). Scoped to a named file + transform/save
            # so a relayed greeting/message keeps its lane.
            or (re.search(
                r"\b(?:said|says|bola|boli|kaha|kahi|"
                r"sangitle|sangitla|sangitli)\b"
                r"|सांगितले|सांगितलं|म्हणाला|म्हणाली|कहा",
                _raw_lower)
                and re.search(r"\.\w+\b", _raw_lower)
                and re.search(
                    r"\b(?:summarise|summarize|summary|"
                    r"saransh|translate|anuvaad|anuvad|"
                    r"proofread|extract|save)\b|सारांश|जतन",
                    _raw_lower)
                and not re.search(
                    r"\b(?:please|now|ata|abhi)\b.*"
                    r"\b(?:summarise|summarize|save|kar|"
                    r"karo)\b\s*$", _raw_lower))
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
        # A trailing thanks is not a reported instruction
        # ("summarise report.txt save to short.md, Priya
        # said thanks" was inert whole): the reporting
        # verb governs gratitude, not the file work.
        if re.search(
                r"\b(?:said|says|bola|boli|kaha|sangitle|"
                r"sangitla)\s+(?:thanks|thank\s+you|"
                r"dhanyavad|shukriya)\b\s*\.?$", _raw_lower):
            _reported = False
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
            # Kal-future imperative ("kal report.txt ka
            # summary short.md me save karo" saved it now);
            # a past report ("kal mi ... banavla hota") and
            # a question about yesterday keep their lanes.
            or (re.match(r"\s*kal\b", _raw_lower)
                and not re.match(
                    r"\s*kal\s+(?:mi|maine|usne|unhone)\b",
                    _raw_lower)
                and re.search(
                    r"\b(?:summary|saransh|saar)\b.*?"
                    r"\bsave\s+(?:karo|kar)\b"
                    r"|\bsave\s+(?:karo|kar)\b.*?"
                    r"\b(?:summary|saransh)\b",
                    _raw_lower))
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
            r"night|week|month|year|hour|monday|tuesday|"
            r"wednesday|thursday|friday|saturday|sunday)\b"
            r"|^\s*daily\b|\bhar\s+(?:roz|din|hafte|mahine)\b"
            r"|\broz\s+(?:subah|shaam|raat)\b"
            r"|\b(?:weekly|monthly)\b[^.]*"
            r"\b(?:report|backup|reminder|summary)\b"
            # MR/HI recurrence frames (crazy282): "dar
            # somvari/aathavdyala...", "mahinyala ekda...",
            # "दर सोमवारी...", "once a week...", "hafte me
            # ek baar..." ran the work once, now.
            r"|\bdar\s+(?:somvari|mangalvari|budhvari|"
            r"guruvaari|shukravari|shanivari|"
            r"ravivari|aathavdyala|mahinyala|roz|divshi)\b"
            r"|\b(?:mahinyala|aathavdyala|varshala)\s+ekda\b"
            r"|दर\s+(?:सोमवारी|मंगळवारी|बुधवारी|गुरुवारी|"
            r"शुक्रवारी|शनिवारी|रविवारी|आठवड्याला|महिन्याला)"
            r"|\bonce\s+a\s+(?:day|week|month|year)\b"
            r"|\b(?:hafte|mahine|din)\s+me\s+ek\s+baar\b"
            # Round14 recurrence (crazy299): har-somvaar/
            # aathavdyala, bare roz, darroj, do-baar
            # frequency ran the work once, now.
            r"|\bhar\s+(?:somvaar|somvar|mangalvaar|"
            r"budhvaar|guruvaar|shukravaar|shanivaar|"
            r"ravivaar|aathavdyala|mahinyala|varshala)\b"
            r"|^\s*roz\b|दररोज(?=\s|$)"
            r"|\b(?:hafte|mahine|din)\s+me\s+"
            r"(?:ek|do|teen|char|\d+)\s+baar\b"
            r"|\b(?:aathavdyat|mahinyat)\s+"
            r"(?:ek|don|teen|char|\d+)\s+vela\b"
            # Round15 recurrence (crazy316): dar
            # mahinyachya pahilya somvari, every fortnight,
            # dar pandhra divsanni, aathavdyatun don vela,
            # twice a month ran the work once, now.
            r"|\bdar\s+mahinyachya\b"
            r"|\bevery\s+fortnight\b"
            r"|\b(?:twice|thrice)\s+a\s+(?:day|week|"
            r"month|year)\b"
            r"|\bdar\s+\w+\s+divsanni\b"
            r"|\b(?:aathavdyatun|mahinyatun)\s+"
            r"(?:ek|don|teen|char|\d+)\s+vela\b"
            r"|दर\s+\S+\s+दिवसांनी(?=\s|$)"
            # Round16 recurrence/standing/trigger
            # (crazy334): darroj-sakali, whenever-changes,
            # badalla-ki, jab-bhi-badle, standing/kayam
            # niyam ran the work once, now.
            r"|\bdarroj\b|\bwhenever\b.*?\bchang\w*\b"
            r"|\bbadal\w*\s+ki\b|\bjab\s+bhi\b.*?"
            r"\bbadl\w*\b|\bstanding\s+instruction\b"
            r"|\bkayam\s+niyam\b|\bdaily\s*\.?$"
            # Round17 recurrence/trigger (crazy352):
            # pratyek-somvari, roj-ratri, jevha-badlel/
            # jab-badle-tab, nehemi/hamesha standing
            # ran the work once, now.
            r"|\bpratyek\s+(?:somvari|mangalvari|"
            r"budhvari|guruvaari|shukravari|shanivari|"
            r"ravivari|divshi|aathavdyala|mahinyala)\b"
            r"|\broj\s+(?:ratri|sakali|sandhyakali|"
            r"subah|shaam|raat)\b"
            r"|\bjevha\b.*?\bbadl\w*\b"
            r"|\bjab\b.*?\bbadl\w*\s+tab\b"
            r"|\b(?:nehemi|hamesha)\b"
            r"(?:[^.;]|\.\w+)*"
            r"\b(?:saransh|summary|save)\b"
            r"|प्रत्येक\s+\S+वारी(?=\s|$)",
            _no_body))
        # A conditional imperative ("if data.csv has
        # duplicates, clean it...") is gated on a state
        # nobody has checked: acting now assumes the
        # condition. No conditional capability exists, so
        # it stays inert like a deferred task. Questions
        # ("what if...") keep their research lane.
        _conditional = bool(re.match(
            r"\s*if\b[^?]*,\s*(?:please\s+)?"
            r"(?:clean|delete|remove|send|email|message|buy|"
            r"book|order|pay|move|rename|create|save|"
            r"summarise|summarize|translate|extract|backup|"
            r"call|open|play|run|upload|download)\b",
            _raw_lower))
        # Thinking-aloud / should-I about file work is not
        # an instruction to do it ("I was thinking of
        # summarising report.txt" read + summarised it;
        # "should I summarise report.txt and save..." saved
        # it). Advice questions without a named file task
        # ("should I buy this laptop") keep their lane.
        _thinking = bool(re.search(
            r"\bthinking\s+(?:of|about)\s+\w+ing\b"
            r"|\bvichar\s+(?:karto|karte|ahe|karatoy)\b"
            r"|\bkay\s+vatatay\b|विचार\s+आहे|काय\s+वाटतं",
            _raw_lower)) and bool(re.search(
            r"\.\w+\b|\b(?:summaris\w+|translat\w+|draft\w*|"
            r"proofread\w*|extract\w*|compar\w+|convert\w*|"
            r"saransh|anuvaad)\b", _raw_lower))
        _should_i_file = bool(re.match(
            r"\s*should\s+i\s+(?:summarise|summarize|translate|"
            r"proofread|extract|compare|convert|draft|delete|"
            r"rename|move|save)\b[^?]*\.\w+\b", _raw_lower))
        # Maybe / when-I-confirm / undecided / hypothetical
        # file work is not an order yet ("maybe summarise
        # report.txt later" read+summarised it; "when I
        # confirm, translate notes.txt" read a file named
        # after the clause; "she asked me to proofread
        # essay.txt, I have not decided" proofread it).
        # A maybe about a TOPIC ("research maybe laptops")
        # has no named file and keeps its lane.
        _work_file = bool(re.search(
            r"\.[a-z]{2,4}\b", _raw_lower)) and bool(
            re.search(
                r"\b(?:summaris\w+|translat\w+|proofread\w*|"
                r"extract\w*|compar\w+|convert\w*|draft\w*|"
                r"saransh|anuvaad|save)\b|सारांश", _raw_lower))
        _maybe_work = _work_file and bool(
            re.match(
                r"\s*(?:maybe|kadachit|perhaps)\b", _raw_lower)
            or re.search(
                r"\b(?:not\s+(?:sure|decided)|haven'?t\s+"
                r"decided|have\s+not\s+decided|ajun\s+"
                r"tharavla\s+nahi)\b", _raw_lower)
            or re.match(
                r"\s*(?:when|if)\s+i\s+(?:confirm|say|say\s+"
                r"go|approve|agree)\b", _raw_lower)
            or re.match(
                r"\s*what\s+would\s+happen\s+if\b",
                _raw_lower)
            or "शायद" in text or bool(re.search(
                r"मत\s+(?:बनाओ|करो|बनाना|बनाएं)", text)))
        # A conditional SAVE half ("summarise report.txt,
        # maybe save to short.md") must not create the file;
        # reading + producing the summary is the certain
        # half, honestly incomplete.
        _maybe_save = bool(re.search(
            r"\bmaybe\s+(?:save|export|write)\b", _raw_lower))
        # Ambiguous which-file work: a transform aimed at
        # "the file / it / that document / the two files"
        # with no named source invented the contents and
        # saved them ("summarise the file, save to
        # short.md"; "compare the two files" web-searched).
        # A topic ("summarise photosynthesis") and a named
        # source keep their lanes; this needs a choice.
        _named_src = bool(re.search(
            r"\b[\w\u0900-\u097f][\w\u0900-\u097f_-]*"
            r"\.(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json)\b",
            re.sub(
                r"\b(?:save|export|write|put|store|dump)\b"
                r"[^.;]{0,60}?\b(?:to|as|in|into)\s+"
                r"(?:a\s+|the\s+|an\s+)?[\w-]+\.\w+\b"
                r"|\b[\w-]+\.\w+\s+(?:mein|me|madhe|मध्ये)\s+"
                r"(?:save|सेव्ह)\b"
                r"|\bsave\s+(?:karo\s+|kar\s+)?[\w-]+\.\w+"
                r"\s+(?:me|mein|madhe)\b", " ", _raw_lower)))
        # Colon content is the material itself ("translate
        # this to Hindi: hello friend"), not a missing source.
        _ambiguous_src = not _named_src and not re.search(
            r":\s*\S", _raw_lower) and bool(
            re.search(
                # The generic source is the verb's object,
                # not a later pronoun ("extract the table
                # from this page and save it to table.csv"
                # is current-page work, not ambiguous).
                r"\b(?:summarise|summarize|translate|proofread|"
                r"extract|compare|convert)\s+"
                r"(?:the\s+table\s+from\s+)?"
                r"(?:it|the\s+file|that\s+file|this\s+file|"
                r"the\s+document|that\s+document|"
                r"this\s+document|the\s+two\s+files|"
                r"both\s+files|the\s+notes|"
                # "the latest/newest file" names no source
                # either (a topic, "the latest news", is
                # not a file and keeps its lane), and a
                # bare pronoun object ("translate that to
                # Hindi", "compare those two and save")
                # is ambiguous while a pronoun+noun
                # ("that sentence", "those two laptops")
                # is content/topic.
                r"the\s+(?:latest|newest|recent|last)\s+"
                r"(?:file|document)|that(?=\s+(?:to|into|in|"
                r"and|save)\b|\s*$)|this(?=\s+(?:to|into|"
                r"and|save)\b)|those\s+two(?=\s+(?:and|"
                r"save)\b|\s*$))\b", _raw_lower)
            or re.match(
                r"\s*which\s+file\s+should\s+i\s+"
                r"(?:summarise|summarize|translate|proofread|"
                r"read|use)\b", _raw_lower)
            or re.search(
                r"\b(?:ti|he|ha|woh|yeh|yah|wo)\s+"
                r"(?:file|document)\b[^.]*"
                r"\b(?:summarise|summarize|translate|proofread|"
                r"anuvaad|saransh)\b"
                r"|\b(?:summarise|summarize|translate|proofread)"
                r"\b[^.]*\b(?:ti|he|ha|woh|yeh|yah|wo)\s+"
                r"(?:file|document)\b",
                _raw_lower))
        # Existence/unless conditionals are the same
        # unchecked-state shape in EN/HI/MR frames ("if
        # report.txt exists summarise it", "jar report.txt
        # asel tar...", "agar notes.txt hai to...", "unless
        # I say stop, summarise..."): acting now assumes the
        # condition. What-happens questions keep their lane.
        _conditional = _conditional or bool(
            re.match(r"\s*(?:if|jar|agar|unless)\b",
                     _raw_lower)
            and not re.search(
                r"\b(?:what happens|kya hoga|kay hoil)\b|\?",
                _raw_lower)
            and re.search(
                r"\.\w+\b|\b(?:delete|send|summarise|"
                r"summarize|translate|save|clean)\b",
                _raw_lower))
        # When-ready / suppose conditionals are the same
        # unchecked state ("when report.txt is ready
        # summarise it" read a file named "when report.txt";
        # "tayar zala ki / ready zala var / jab taiyaar ho
        # jaye to / jab mile to" ran the work now;
        # "suppose report.txt had errors, summarise it"
        # read the destination as a second source).
        _conditional = _conditional or bool(
            re.search(
                r"\bwhen\b.*?\b(?:is\s+)?(?:ready|done|"
                r"finished|available)\b"
                r"|\b(?:tayar|taiyaar|ready)\s+"
                r"(?:zala|zale|zali|ho|ho\s+jaye|jaye)\b"
                r"|\bjab\b.*?\b(?:taiyaar|tayar|ready|"
                r"mile|mil\s+jaye)\b"
                r"|\bsuppose\b.*?\.\w+\b",
                _raw_lower)
            and not re.search(r"\?", _raw_lower)
            and re.search(
                r"\.\w+\b|\b(?:summarise|summarize|summary|"
                r"saransh|save|delete|send|translate)\b",
                _raw_lower))
        # Past self-report and example frames are not orders
        # ("I summarised report.txt yesterday" re-summarised
        # it; "example: summarise report.txt and save..."
        # saved it).
        _past_or_example = bool(
            re.match(
                r"\s*(?:example|udaharan|for example|e\.g\.)"
                r"\s*[:,]"
                # Round16 example frames (crazy334):
                # for-example/udaharan-mhanun without a
                # colon ran the example work.
                r"|\s*(?:for\s+example|udaharan\s+mhanun)\b"
                r"|\s*उदाहरण\s+म्हणून(?=\s|$)", _raw_lower)
            or re.search(
                r"\blast\s+(?:week|month)\b.*\b(?:kela|kiya|"
                r"banavla|banaya)\s+(?:hota|tha)\b",
                _raw_lower)
            or re.match(
                r"\s*i\s+(?:summarised|summarized|translated|"
                r"deleted|sent|wrote|drafted|saved|read)\b"
                r".*\b(?:yesterday|last\s+week|already)\b",
                _raw_lower)
            # Past frame first ("yesterday I summarised
            # report.txt and saved to short.md" re-ran it)
            # and HI/MR past self-reports ("maine kal...
            # save kiya tha", "mi kal...save kela hota").
            or re.match(
                r"\s*yesterday\s+i\s+(?:summarised|"
                r"summarized|translated|deleted|sent|wrote|"
                r"drafted|saved|read)\b", _raw_lower)
            or re.search(
                r"\b(?:maine|mi)\s+kal\b.*\b(?:kiya|kela|"
                r"banavla|banaya|lihila|likha|pathavla|"
                r"bheja)\s+(?:tha|thi|hota|hoti)\b",
                _raw_lower)
            or re.search(
                r"\bkal\s+mi\b.*\b(?:banavla|banavle|"
                r"lihila|pathavla)\s+hota\b", _raw_lower)
            # Hypothetical file work is not an order
            # ("imagine summarising...", "what if you
            # summarised...", "had I asked you to...",
            # "supposing...existed", "in theory...",
            # "kalpanik:..." all read + saved). Scoped to
            # a named file so topic hypotheticals keep
            # their research lane.
            or (re.match(
                r"\s*(?:imagine|supposing|in\s+theory|"
                r"kalpanik|hypothetically)\b"
                r"|\s*what\s+if\s+you\b"
                r"|\s*had\s+i\s+asked\b", _raw_lower)
                and re.search(r"\.\w+\b", _raw_lower))
            # Devanagari conditional ("जर report.txt तयार
            # असेल तर सारांश...जतन कर" ran it now): the
            # jar/agar gate above only spoke Roman script.
            or (re.match(r"\s*जर\b", _raw_lower)
                and "तर" in _raw_lower
                and re.search(r"\.\w+\b", _raw_lower))
            # Attribution/story/dream/quoted/example and
            # only-if/were/tarach frames (crazy261):
            # "according to Priya, summarise report.txt...",
            # "Priya ke mutabik/chya mate/च्या मते...",
            # "in the story, she summarises...", "dream
            # me/swapnat...save kiya/kela", "quoted
            # instruction:...", "example ke liye/
            # udaharanarth...", "only if...is final",
            # "were report.txt ready,...", "...asel
            # tarach...save kar" all ran the work now.
            # Attribution to a named FILE ("according to
            # report.txt summarise it") is source work,
            # not a person relaying an order.
            or (re.search(r"\.\w+\b", _raw_lower) and (
                re.match(
                    r"\s*according\s+to\s+(?![\w-]+\.\w+\b)"
                    r"[^,.;]+,", _raw_lower)
                or re.search(
                    r"\b(?:ke\s+mutabik|chya\s+mate)\b"
                    r"|च्या\s+मते|के\s+मुताबिक", _raw_lower)
                or re.match(
                    r"\s*(?:in\s+(?:the|a)\s+story\b|quoted\s+"
                    r"(?:instruction|message|text)\s*:|"
                    r"example\s+ke\s+liye\b|udaharanarth\b|"
                    r"उदाहरणार्थ(?=\s|$))", _raw_lower)
                or re.search(
                    r"\b(?:dream\s+me|swapnat|kalpanet)\b",
                    _raw_lower)
                or re.match(
                    r"\s*(?:only\s+if|were\s+[\w-]+\.\w+\s+"
                    r"(?:ready|final|done))\b", _raw_lower)
                or re.search(
                    r"\b(?:asel|asla|asli)\s+tarach\b"
                    r"|\btarach\b[^.]*\b(?:save|saransh)\b",
                    _raw_lower)
                # Opinion/as-per/notes-say attribution,
                # rumour/hearsay, novel/kahaani/kadambari
                # story, sapne dream, kaash/ideal-world/
                # wish/maan-lo/grihit hypothetical and
                # bataya-tha reported frames (crazy282) ran
                # the relayed work now. Attribution to a
                # named file ("as per report.txt, summarise
                # it") is source work and keeps its lane.
                or re.match(
                    r"\s*(?:in\s+[\w']+(?:\s+[\w']+)?\s+"
                    r"opinion\b|as\s+per\s+(?![\w-]+\.\w+\b)"
                    r"(?:the\s+|a\s+)?[\w']+\b|according\s+to\s+"
                    r"(?![\w-]+\.\w+\b)[\w']+\s+"
                    r"(?:summarise|summarize|save|translate)\b|"
                    r"(?:my\s+)?(?:notes|notebook|diary)\s+"
                    r"(?:say|says)\b|in\s+(?:the|a)\s+"
                    r"(?:novel|book|film|movie)\b|"
                    r"(?:kahaani|kahani|kadambari|gosht)\s+"
                    r"(?:me|madhe)\b|"
                    r"(?:rumour|rumor|afwaah|afwah)\s+hai\s+ki\b|"
                    r"suna\s+hai\s+ki\b|aikla\s+ahe\s+ki\b|"
                    r"sapne\s+me\b|kaash\b|"
                    r"in\s+an\s+ideal\s+world\b|"
                    r"wish\s+you\s+would\b|maan\s+lo\s+ki\b|"
                    r"grihit\s+dhara\s+ki\b|"
                    r"अफवा\s+आहे\s+की(?=\s|$)|"
                    r"ऐकलं\s+आहे\s+की(?=\s|$)|"
                    r"स्वप्नात(?=\s|$)|काश(?=\s|$)|"
                    # Round14 frames (crazy299): told-me /
                    # kehne-par / sangnyavarun attribution,
                    # word-is / log-kehte / lok-mhantat /
                    # charcha hearsay, play/natak/serial/
                    # film story, neend/jhopet/my-dream,
                    # samja/theoretically/kalpana-kara
                    # hypothetical ran the relayed work.
                    r"from\s+what\s+[\w']+\s+told\s+me\b|"
                    r"word\s+is\s+that\b|"
                    r"(?:log|lok)\s+(?:kehte\s+hain|mhantat)"
                    r"\s+ki\b|लोक\s+म्हणतात\s+की(?=\s|$)|"
                    r"charcha\s+(?:hai|ahe)\s+ki\b|"
                    r"in\s+(?:the|a)\s+(?:play|serial|drama)"
                    r"\b|(?:natak|serial|film)\s+(?:madhe|me)"
                    r"\b|neend\s+me\s+dekha\b|झोपेत(?=\s|$)|"
                    r"in\s+my\s+dream\b|theoretically\b|"
                    r"kalpana\s+kara\b|"
                    # Round15 frames (crazy316): mentioned-
                    # that/ishara/bolnyanusar attribution,
                    # gossip hearsay, afsana/katha story,
                    # sapna-padla/khwab dream ran relayed
                    # work now.
                    r"[\w']+\s+mentioned\s+that\b|"
                    r"[\w']+\s+ne\s+ishara\s+kiya\s+ki\b|"
                    r"[\w']+\s+chya\s+(?:bolnyanusar|"
                    r"sangnyanusar|mhannyanusar)\b|"
                    r"\S+\s+च्या\s+म्हणण्यानुसार(?=\s|$)|"
                    r"gossip\s+hai\s+ki\b|"
                    r"(?:afsana|katha)\s+(?:me|madhe)\b|"
                    r"कथा\s+मध्ये(?=\s|$)|"
                    r"sapna\s+padla\s+ki\b|"
                    r"स्वप्न\s+पडलं\s+की(?=\s|$)|"
                    r"khwab\s+me\s+dekha\b|"
                    # Round16 frames (crazy334): afwah-hai,
                    # charcha-suru, kalpana-kar, jar-mhatla
                    # hypothetical, quotation/novel/headline
                    # relay ran the mentioned work.
                    r"(?:afwah|afwaah)\s+hai\b|"
                    r"charcha\s+suru\b|kalpana\s+kar\b|"
                    r"jar\b.*\btar\b.*\bkay\s+hoil\b|"
                    r"quotation\s+madhe\b|"
                    r"novel\s+(?:madhe|me)\b|"
                    r"headline\s+hai\b|"
                    r"अफवाह\s+है(?=\s|$)|"
                    r"स्वप्नात\s+दिसलं(?=\s|$)|"
                    # Round17 frames (crazy352): aikiv/
                    # bolbaala/log-kehte hearsay, manat-
                    # vichar/dharun-chal/samajh-lo/what-if/
                    # kalpana-lokat hypothetical, natkat
                    # story, udaharan-dakhvaycha/misaal
                    # example, dream-sequence/swapnatil
                    # dream ran the mentioned work.
                    r"aikiv\s+aahe\b|bolbaala\s+aahe\b|"
                    r"log\s+kehte\s+hain\b|"
                    r"manat\s+vichar\s+aala\b|"
                    r"dharun\s+chal\b|samajh\s+lo\b|"
                    r"what\s+if\b|kalpana\s+lokat\b|"
                    r"natkat\b|"
                    r"udaharan\s+dakhvaycha\b|"
                    r"misaal\s+ke\s+taur\s+par\b|"
                    r"dream\s+sequence\b|swapnatil\b|"
                    r"ऐकिव\s+आहे(?=\s|$)|"
                    r"समझ\s+लो(?=\s|$)|नाटकात(?=\s|$)|"
                    r"मिसाल\s+के\s+तौर\s+पर(?=\s|$))",
                    _raw_lower)
                or re.search(
                    r"\b(?:ke\s+kehna|ke\s+kehane|ke\s+"
                    r"kehne)\s+par\b|\bchya\s+sangnyavarun\b"
                    r"|\bsamja\b.*\btar\b.*\b(?:kay|"
                    r"kya)\s+(?:hoil|hoga)\b"
                    r"|\b(?:ho\s+gaya\s+tha|zala\s+hota|"
                    r"zale\s+hote|was\s+finished|"
                    r"magch\w*\s+kaam\s+hot\w*)\b"
                    # Round15 past self-reports (crazy316):
                    # "kal maine...save kiya tha", "parva
                    # mi...save kela hota" re-ran it.
                    r"|\b(?:kal|parva)\s+(?:maine|mi)\b.*"
                    r"\b(?:kiya|banaya|likha|kela|banavla|"
                    r"lihila)\s+(?:tha|thi|hota|hoti)\b"
                    # Round17 past reports (crazy352):
                    # "gelya mahinyat...save kela hota",
                    # "pichhle saal...save kiya tha"
                    # re-ran finished work.
                    r"|\b(?:gelya|magchya|pichhle|pichle)\b"
                    r".*\b(?:kela|kiya|banavla|banaya|"
                    r"lihila|likha)\s+(?:hota|hoti|tha|thi)\b",
                    _raw_lower)
                or re.search(
                    r"\b(?:bataya|bataaya)\s+tha\s+ki\b"
                    r"|\bwas\s+(?:yesterday'?s|last\s+\w+'?s)\s+"
                    r"(?:task|work|job)\b"
                    r"|\bkal\s+ka\s+kaam\s+tha\b"
                    r"|\bkalcha\s+kaam\s+hota\b",
                    _raw_lower)))
            # Past passive reports (crazy261): "last month
            # summarising report.txt to short.md was
            # done", "पुर्वी...जतन केला होता", "pehle...
            # save kiya gaya tha" re-ran finished work.
            # A sequence opener ("pehle report.txt padho")
            # has no past-passive marker and keeps its lane.
            or (re.search(r"\.\w+\b", _raw_lower) and re.search(
                r"\bwas\s+done\b|\bkiya\s+gaya\s+tha\b"
                r"|केला\s+होता|केले\s+होते", _raw_lower)
                and re.match(
                    r"\s*(?:last\s+(?:month|year|week)|"
                    r"pehle|पुर्वी|पूर्वी)(?=\s|$)",
                    _raw_lower)))
        # A choice between sources names no source ("one of
        # the reports", "report.txt or notes.txt whichever
        # is newer" summarised one and claimed the choice).
        _choice_src = bool(re.search(
            r"\bone\s+of\s+the\s+(?:reports?|files?|"
            r"documents?|notes?)\b"
            r"|\bwhichever\s+(?:is\s+)?(?:newer|newest|"
            r"latest|bigger|smaller|longer|shorter)\b"
            r"|\bkonti\s+(?:file|report)\b[^.]*\bnavin\b",
            _raw_lower))
        # A comparative/demonstrative/plural report with no
        # named source is the same choice ("summarise the
        # newer/that/latest/bigger report, save to out.md"
        # and "donhi/both report cha saransh" created the
        # destination from invented contents). A named
        # source ("that report.txt") keeps its lane.
        _choice_src = _choice_src or bool(
            not _named_src and re.search(
                r"\b(?:newer|newest|latest|bigger|smaller|"
                r"longer|shorter|that|this|both|donhi|"
                r"dono)\s+(?:reports?|files?|documents?)\b"
                r"[^.]*\b(?:summarise|summarize|summary|"
                r"saransh|saar|translate|proofread|save)\b"
                r"|\b(?:summarise|summarize|summary|"
                r"saransh|saar)\b[^.]*\b(?:newer|newest|"
                r"latest|bigger|smaller|longer|shorter|"
                r"that|both|donhi|dono)\s+"
                r"(?:reports?|files?|documents?)\b"
                # Other/whichever/indefinite and HI/MR
                # demonstrative sources name no source
                # either ("the other report", "whichever
                # file", "some/a report", "dusri file ka
                # summary", "yeh wali file", "hi file cha
                # saransh", "konti tari file" invented the
                # contents and saved them).
                r"|\b(?:summarise|summarize|translate|"
                r"proofread)\s+(?:the\s+other|whichever|"
                r"some|a|an|any)\s+(?:reports?|files?|"
                r"documents?)\b"
                r"|\b(?:dusri|dusra|dusre|dusrya)\s+"
                r"(?:file|report|document)\b"
                r"|\b(?:yeh|ye|woh|wo)\s+wali\s+"
                r"(?:file|report)\b"
                r"|\bhi\s+(?:file|report)\b[^.]*"
                r"\b(?:saransh|saar|summary)\b"
                r"|\bkonti\s+tari\s+(?:file|report)\b"
                # Previous/same/last/each/every and HI/MR
                # pichli/magchi/woh sources name no source
                # either (crazy261: "the previous/that
                # same/last file", "each/every report",
                # "pichli/magchi/woh file ka/cha summary/
                # saransh", "the report from yesterday"
                # invented the contents and saved them).
                r"|\b(?:previous|same|last|each|every)\s+"
                r"(?:reports?|files?|documents?)\b"
                r"|\b(?:pichli|pichla|magchi|magcha|woh|wo|"
                r"ti|hi)\s+(?:file|report|document)\b[^.]*"
                r"\b(?:summary|saransh|saar)\b"
                r"|\b(?:report|file|document)\s+from\s+"
                r"(?:yesterday|last\s+\w+)\b"
                # Comparative/indefinite HI/MR sources
                # (crazy282): "choti/mothi/lahan/badi file
                # ka/cha summary/saransh", "some of the
                # files", "a few reports", "kuch files",
                # "the oldest/biggest file/report" named
                # no source and invented the contents.
                r"|\b(?:choti|chhoti|chhota|mothi|motha|"
                r"lahan|badi|bada)\s+(?:file|report|"
                r"document)\b[^.]*\b(?:summary|saransh|"
                r"saar)\b"
                r"|\b(?:summarise|summarize|translate|"
                r"proofread)\s+(?:some\s+of\s+the|a\s+few|"
                r"some|few)\s+(?:reports?|files?|"
                r"documents?)\b"
                r"|\b(?:kuch|kahi)\s+(?:files?|reports?)\b"
                r"[^.]*\b(?:summary|saransh|saar)\b"
                r"|\b(?:oldest|earliest|biggest|smallest|"
                r"longest|shortest)\s+(?:reports?|files?|"
                r"documents?)\b"
                # Ordinal/positional/qualitative and
                # HI/MR pahili/pehli/mahatvachi/varchi/
                # neeche-wali/sarva sources (crazy299)
                # name no source either.
                r"|\b(?:second|third|fourth|top|bottom|"
                r"main|important)\s+(?:reports?|files?|"
                r"documents?)\b"
                r"|\b(?:pahili|pahila|pehli|pehla|"
                r"mahatvachi|mahatvacha|varchi|varcha|"
                r"khali|khalchi)\s+(?:file|report|"
                r"document)\b"
                r"|\bdusrya\s+kramankachi\s+(?:file|"
                r"report)\b"
                r"|\b(?:neeche|upar)\s+wali\s+(?:file|"
                r"report)\b"
                r"|\b(?:sarva|sagle|sab)\s+(?:files?|"
                r"reports?)\b[^.]*\b(?:summary|saransh|"
                r"saar)\b"
                # New/old/any/remaining sources (crazy316):
                # "navin/purani/juni/kontihi file cha/ka
                # saransh/summary", "koi bhi file",
                # "the remaining files", "urlelya files"
                # name no source either.
                r"|\b(?:navin|purani|purana|juni|juna|"
                r"kontihi|kontahi|urlelya|urlele)\s+"
                r"(?:files?|reports?|documents?)\b[^.]*"
                r"\b(?:summary|saransh|saar)\b"
                r"|\bkoi\s+bhi\s+(?:file|report|"
                r"document)\b"
                r"|\bremaining\s+(?:files?|reports?|"
                r"documents?)\b"
                # Round16 ambiguous sources (crazy334):
                # baaki/rahilelya/mothya/to-document/
                # woh-wala/tich/next/pudchi/any-three/
                # kontyahi-teen/bigger-document name no
                # source either.
                r"|\b(?:baaki|rahilelya|rahilele|mothya|"
                r"mothe|tich|next|pudchi|pudcha)\s+"
                r"(?:files?|reports?|documents?)\b"
                r"|\bto\s+document\s+cha\b"
                r"|\bwoh\s+wala\s+(?:document|file|report)\b"
                r"|\bany\s+(?:three|teen|two|don|\d+)\s+"
                r"(?:files?|reports?|documents?)\b"
                r"|\bkontyahi\s+(?:teen|don|\d+)\s+"
                r"(?:files?|reports?)\b"
                r"|\bbigger\s+(?:document|file|report)\b"
                r"|बाकी\s+(?:files?|reports?)"
                # Round17 ambiguous sources (crazy352):
                # sarvat-lamb/sabse-lambi/aakhri/
                # shevtchi/tisri/kontya-tari/kisi/
                # mahatvachya/favourite/pathavlelya/
                # jodlelya/desktop-varchya name no
                # source either.
                r"|\b(?:sarvat|sabse)\s+\w+\s+"
                r"(?:files?|reports?|documents?)\b"
                r"|\b(?:aakhri|shevtchi|shevtcha|tisri|"
                r"tisra|tisrya|kisi|mahatvachya|"
                r"mahatvachi|pathavlelya|jodlelya|"
                r"varchya|varcha)\s+"
                r"(?:files?|reports?|documents?)\b"
                r"|\bkontya\s+tari\s+"
                r"(?:files?|reports?|documents?)\b"
                r"|\b(?:favourite|favorite)\s+"
                r"(?:files?|reports?|documents?)\b",
                _raw_lower))
        # Bulk duplicate deletion names no exact file
        # ("organise downloads and delete duplicates",
        # "downloads madhle duplicate files delete kar"
        # planned a whole-goal DELETE_FILE): which files
        # are duplicates is unchecked state, so it stays
        # inert like the list-only duplicate shapes.
        _bulk_dup_delete = bool(
            re.search(r"\b(?:delete|remove)\b", _raw_lower)
            and re.search(r"\bduplicates?\b", _raw_lower)
            and not re.search(
                r"\b[\w-]+\.(?:txt|md|pdf|docx|xlsx|csv|"
                r"pptx|log|json)\b", _raw_lower))
        # How-to questions about named file work ask for an
        # explanation, not the work ("how do I summarise
        # report.txt and save to short.md" saved it; "how
        # do I delete report.txt safely" planned DELETE).
        _howto_file = bool(
            re.search(r"\.\w+\b", _raw_lower)
            and (re.match(
                r"\s*how\s+(?:do|can|should)\s+i\s+"
                r"(?:summarise|summarize|translate|delete|"
                r"save|extract|convert|draft|proofread|"
                r"rename|move|merge)\b", _raw_lower)
                or re.search(
                    r"\b(?:kasa|kase|kaise)\b[^.]*"
                    r"\b(?:banavaycha|banavayche|karaycha|"
                    r"karayche|banana|karna)\b", _raw_lower)))
        if _howto_file and not _own_clause:
            return [(ToolCapability.GENERATE_TEXT, text,
                     "Produce the result")]
        if _maybe_save and not _own_clause:
            _ms_src = re.search(
                r"\b([\w\u0900-\u097f][\w\u0900-\u097f_-]*"
                r"\.(?:txt|md|pdf|docx|xlsx|csv|log|json))\b",
                _raw_lower)
            self._decomposition_incomplete = True
            if _ms_src:
                return [(ToolCapability.READ_FILE,
                         _ms_src.group(1),
                         "Read the local file"),
                        (ToolCapability.GENERATE_TEXT, text,
                         "Produce the result")]
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        # Cancel/stop/pause of file work is not the work
        # (crazy334: "cancel summarising report.txt",
        # "saransh thambav", "summary band karo/radda kar",
        # "pause summarising" ran the summary). Scoped to
        # summary/file/work nouns so media stop keeps its
        # lane.
        _cancel_work = bool(re.search(
            # Round17 (crazy352): abort/resume and
            # thambava/punha-suru shapes, and a named
            # file's dot must not break the clause span
            # ("summarising report.txt thambava").
            r"\b(?:cancel|pause|stop|abort|resume|"
            r"thambav\w*|radda|rok\s+do|band\s+karo)\b"
            r"(?:[^.;]|\.(?:txt|md|pdf|docx|csv)\b)*"
            r"\b(?:summar\w+|saransh|summary|kaam|work|"
            r"file)\b"
            r"|\b(?:summar\w+|saransh|summary|kaam)\b"
            r"(?:[^.;]|\.(?:txt|md|pdf|docx|csv)\b)*"
            r"\b(?:thambav\w*|radda|band\s+karo|"
            r"rok\s+do|cancel|punha\s+suru)\b"
            r"|(?:सारांश|काम)\s+थांबव", _raw_lower))
        if (_reported or _deferred or _recurring
                or _cancel_work
                or _conditional or _thinking or _maybe_work
                or _should_i_file or _ambiguous_src
                or _past_or_example or _choice_src
                or _bulk_dup_delete
                or _future_imperative) and not _own_clause:
            self._decomposition_incomplete = True
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        # Extracting/listing email addresses FROM a source is
        # a read+transform, never a send: the noun "email"
        # must not pull it into the send lane.
        _extract_addresses = bool(re.search(
            r"^\s*(?:extract|list|find|show|get)\b.*"
            r"\b(?:email|emails|e-mail)\b.*"
            r"\b(?:from|in)\b.*\."
            r"(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json)\b",
            _raw_lower)
            # Indic extract frame, incl. a send-to-extracted
            # tail the generic lane marks incomplete
            # ("contacts.txt madhun emails kadh ani tyanna
            # newsletter pathav" was a send-lane refusal
            # with the extraction dropped).
            or re.search(
                r"\.\w+\b.*\b(?:madhun|madhe|se)\b.*"
                r"\b(?:emails?|phone|numbers?)\b.*"
                r"\b(?:kadh|kadha|nikalo)\b", _raw_lower))
        # Send/draft lane first: a consequential send binds an
        # exact recipient + exact/generated body deterministically.
        # The site-operate override and the LLM decomposer must
        # never paraphrase the body, invent a recipient, or turn
        # a draft/deferred/negated shape into a send.
        from friday.planner.send_lane import (
            intent_to_caps, parse_send_goal)
        # A terminal compound ("terminal me git status chalao
        # aur mumma ko message bhejo") is a command plus a
        # second clause, not a send whose body is the whole
        # goal (crazy166): the generic lane plans the exact
        # RUN_COMMAND and marks the rest incomplete.
        _terminal_compound = bool(re.match(
            r"^(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)\s+.+?\s+"
            r"(?:chalao|chalav|chala\s+do|run\s+karo)"
            # Comma second clause too (crazy291): a
            # negated sibling ("push ko haath mat
            # lagao") was swallowed by the send lane.
            r"(?:\s*,\s*|\s+(?:and|aur|then|phir|ani|mag)\s+)",
            _terminal_goal_text(text).strip(),
            re.IGNORECASE)) or bool(re.match(
            # Command-first frame-after compound ("git status
            # chalao terminal me aur mumma ko bhejo"): same
            # command-plus-clause shape, send lane must not
            # swallow it (merge crazy164+crazy166).
            r"^.+?\s+(?:chalao|chalav|chala\s+do|run\s+karo)\s+"
            r"(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)\s*,?\s+"
            r"(?:and|aur|then|phir|ani|mag)\s+",
            _terminal_goal_text(text).strip(),
            re.IGNORECASE))
        # Compound transform + consequential tail ("draft
        # email from notes.txt then delete notes.txt",
        # "summarise report.txt save to short.md and send
        # short.md to mom", "make table... and email
        # prices.csv to boss"): the send lane cannot bind
        # the tail, and swallowing the goal dropped the
        # delete/send half while claiming complete. The
        # generic lane plans every half in order, with the
        # consequential step gated downstream.
        _compound_tail = bool(
            re.search(
                r"\b(?:then|and|after)\b[^.]*\bdelete\s+"
                r"[\w-]+\.\w+\b"
                r"|\bdelete\s+[\w-]+\.\w+\s+after\b",
                _raw_lower)
            or re.search(
                r"\bsave\s+to\s+[\w-]+\.\w+\b[^.]*"
                r"\b(?:and|then)\s+(?:send|email|mail|"
                r"message|whatsapp|telegram|forward|"
                r"share)\s+"
                r"(?:[\w-]+\.\w+|it)\s+(?:to|with)\s+\w+"
                r"|\b(?:and|then)\s+(?:email|mail)\s+"
                r"(?:[\w-]+\.\w+|it)\s+to\s+\S+@\S+"
                # Indic address-first mail tail
                # (crazy352): "aur rahul@example.com ko
                # mail karo" dropped the tail.
                r"|\b(?:save|summary|saransh)\b[^;]*"
                r"\S+@\S+\s+(?:ko|la)\s+(?:mail|email)\s+"
                r"(?:karo|kar)\b", _raw_lower)
            # Share/HI/MR send tails after a covered save
            # ("...save kar ani short.md Priya la pathav"
            # was refused whole by the send lane, "...save
            # karo aur short.md Priya ko bhej do" read the
            # destination as a source): generic lane plans
            # the covered half, tail honestly incomplete.
            or re.search(
                r"\b(?:save|summary|saransh)\b[^;]*"
                r"\b(?:share|pathav|pathva|bhej|bhejo|"
                r"bhej\s+do)\b", _raw_lower)
            # Draft-from-source plus ANY delete mention
            # (crazy227): HI/MR tails ("notes.txt varun
            # draft bana ani notes.txt delete kar",
            # "...phir notes.txt hata do", "delete it")
            # and prohibited tails ("do not delete
            # notes.txt", "delete mat karo") were refused
            # whole by the send lane, dropping the draft;
            # the generic lane plans read+produce with
            # the exact gated delete, or no delete when
            # prohibited.  The source must be governed by
            # from/varun/se/madhun or precede the draft,
            # so a bare draft+delete keeps the send lane.
            or (re.search(
                r"\b(?:delete|hatao|hata\s+do|mitao|"
                r"kadhun\s+(?:tak|taka))\b", _raw_lower)
                and re.search(
                    r"\b(?:draft|write|compose)\b", _raw_lower)
                and re.search(r"\b(?:email|mail)\b",
                              _raw_lower)
                and re.search(
                    r"\b(?:from|varun|se|madhun|madhe)\b"
                    r"[^.]*\.[\w]+\b"
                    r"|\.[\w]+\b[^.]*\b(?:varun|se|madhun)\b"
                    r"[^.]*\b(?:draft|write|compose)\b",
                    _raw_lower)))
        # A saying-frame send plus a delete tail ("message
        # Priya saying hi and delete notes.txt") is refused
        # by the send lane as compound work; bypassing it
        # planned both halves.  Transform+delete compounds
        # carry no saying frame and keep the generic lane.
        _saying_send = bool(re.match(
            r"(?:message|email|dm|text|mail)\s+\S+.*\bsaying\b",
            _raw_lower))
        # A reported message/forward/notification is
        # mentioned content, not a send (crazy326).
        _reported_msg = bool(re.search(
            r"\b(?:message|forward|notification)\s+"
            r"(?:madhe|me|mein)\s+(?:ala|aaya|ahe|hai)\b",
            _raw_lower))
        _send_intent = None if (_extract_addresses
                                or _terminal_compound
                                or _reported_msg
                                or (_compound_tail
                                    and not _saying_send)) \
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
        # A reported message/forward/notification is
        # mentioned content, not a send (crazy326:
        # "message madhe ala ahe terminal me git push
        # chalao" planned SEND_MESSAGE to "madhe").
        if re.search(
                r"\b(?:message|forward|notification)\s+"
                r"(?:madhe|me|mein)\s+(?:ala|aaya|ahe|hai)\b",
                text_lower):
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
            r"\b([\w\u0900-\u097f][\w\u0900-\u097f ./_-]*"
            r"\.(?:txt|md|pdf|docx|xlsx|csv|"
            r"pptx|log|json)(?:\.bak)?)\b",
            positive, re.IGNORECASE)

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
                             r"pptx|log|json|py|pyw|js|ts|tsx|jsx|"
                             r"mjs|cjs|java|c|cpp|html|css|scss|"
                             r"yaml|yml|toml|rs|rb|php|go|vue|kt|swift|dart|hpp|cs|sh|ps1|sql|ipynb|svelte|astro|zig|lua|pl|ex|erl|hs|scala|clj|jl|mm|m|r|mts|cts|pyi|pyx|pxd|nim|cr|sol|move|odin|gleam|ml|fs|fsx|vb|pas|f90|asm|cu|cuh|glsl|wgsl|proto|graphql|gql|prisma|tf|tfvars|hcl|nix|gradle|xml|ini|cfg|conf|d|v|res|re|dhall|h|kts|groovy|exs|sbt|build|bicep|rego|cue|jsonnet|star|bzl)$",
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
                                "update", "modify",
                                # "change the heading in
                                # report.txt" (crazy282): the
                                # file follows "in", the thing
                                # changed is not its name.
                                # "replace Nashik with Satara
                                # in notes.txt" (crazy316) is
                                # the same identity shape.
                                "change", "replace",
                                "substitute", "swap",
                                # find-all-in-file shape
                                # (crazy146).
                                "find", "all", "list", "get",
                                # Scoped part of a source:
                                # "only chapter 2 of book.txt",
                                # "only first paragraph of
                                # letter.txt" -- the file
                                # follows "of", the scope is
                                # not part of its name.
                                "summarise", "summarize",
                                "translate", "proofread",
                                "extract", "condense",
                                "only")):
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
                "total", "totals", "sum", "preview",
                # Time lead-ins are not part of the name
                # ("today summarise report.txt" read a file
                # named after the whole clause).
                "today", "aaj", "ata", "abhi",
                "file", "banao", "banav", "bana", "hatao",
                "mitao", "kadha", "likho", "liha",
                # Verb-first delete (crazy218): "kadhun taka
                # notes.txt" / "काढून टाक notes.txt" named
                # the whole goal as the delete target.
                "erase", "hata", "mita", "kadhun", "taka",
                "tak", "de", "हटाओ", "हटा", "मिटाओ", "मिटा",
                "काढा", "काढून", "टाक", "टाका", "दो",
                # Only-markers are not part of the name
                # (crazy253: "fakt notes.txt vach" read a
                # file named "fakt notes.txt").
                "sirf", "fakt", "only", "bas", "keval", "trash"}
            while len(tokens) > 1 and "." not in tokens[0] \
                    and tokens[0].lower().strip(".,;:") in _lead:
                tokens.pop(0)
            kept = []
            for tok in tokens:
                kept.append(tok.strip(".,;:"))
                if re.search(r"\.(?:txt|md|pdf|docx|xlsx|csv|"
                             r"pptx|log|json|py|pyw|js|ts|tsx|jsx|"
                             r"mjs|cjs|java|c|cpp|html|css|scss|"
                             r"yaml|yml|toml|rs|rb|php|go|vue|kt|swift|dart|hpp|cs|sh|ps1|sql|ipynb|svelte|astro|zig|lua|pl|ex|erl|hs|scala|clj|jl|mm|m|r|mts|cts|pyi|pyx|pxd|nim|cr|sol|move|odin|gleam|ml|fs|fsx|vb|pas|f90|asm|cu|cuh|glsl|wgsl|proto|graphql|gql|prisma|tf|tfvars|hcl|nix|gradle|xml|ini|cfg|conf|d|v|res|re|dhall|h|kts|groovy|exs|sbt|build|bicep|rego|cue|jsonnet|star|bzl)$",
                             tok, re.IGNORECASE):
                    break
            return " ".join(kept) or str(raw or "").strip()

        _file_name = _named_file(_file_m.group(1)) if _file_m else ""
        _all_files = []
        for _tok in re.findall(
                r"\b((?:[\w-]+/)*[\w\u0900-\u097f]"
                r"[\w\u0900-\u097f_-]*"
                # Dotted stem identity (crazy271:
                # notes.final.txt truncated to final.txt).
                r"(?:\.[\w-]+)*"
                r"\.(?:txt|md|pdf|docx|xlsx|csv|"
                r"pptx|log|json)(?:\.bak)?)\b",
                positive, re.IGNORECASE):
            # Dotted code constructs are not files
            # (crazy253: console.log read as a source).
            if _tok.lower().split("/")[0].split(".")[0] in (
                    "console", "os", "sys", "math", "json") \
                    and "/" not in _tok:
                continue
            if _tok.lower() not in [f.lower() for f in _all_files]:
                _all_files.append(_tok)
        # An explicit DESTINATION is governed by a save shape
        # ("save to out.md", "summary.txt mein save karo",
        # "summary.txt मध्ये सेव्ह कर"). A second named file
        # without one is another SOURCE ("draft from
        # resume.txt and job.txt" created over job.txt).
        _dest_m = re.search(
            r"\b(?:distil|distill|condense)\b[^;]{0,80}?"
            r"\binto\s+(?:a\s+|the\s+|an\s+)?"
            r"([\w\u0900-\u097f][\w\u0900-\u097f_-]*"
            r"\.(?:txt|md|csv|docx|xlsx|pdf|json|log|pptx))\b",
            positive, re.IGNORECASE) or re.search(
            r"\b(?:save|saving|saved|export|write|put|store|"
            # Transform-into destination ("distil
            # report.txt into short.md" was verify-only:
            # no save verb governed the destination).
            r"dump|distil|distill|condense)\b[^.;]{0,60}?"
            r"\b(?:to|as|in|into)\s+(?:a\s+|the\s+|an\s+)?"
            # A path destination ("save to downloads/
            # short.md", "../short.md", "C:/x/short.md"):
            # the basename is the destination, never a
            # source to read.
            r"(?:[\w.:-]+[/\\])*"
            r"([\w\u0900-\u097f][\w\u0900-\u097f_-]*"
            r"\.(?:txt|md|csv|docx|xlsx|pdf|json|"
            r"log|pptx|py|js|ts|java|c|cpp|html|css|yaml|"
            r"yml|toml))\b", positive, re.IGNORECASE) \
            or re.search(
            r"\b([\w\u0900-\u097f][\w\u0900-\u097f_-]*"
            r"\.(?:txt|md|csv|docx|xlsx|pdf|json|"
            r"log|pptx))\s+(?:mein|me|madhe|मध्ये)\s+"
            # Placement into a named file is a destination
            # too ("brief.md madhe tak", "brief.md me daal
            # do" read the destination as a second source
            # and created nothing).
            r"(?:save|सेव्ह|जतन|tak|taka|daal|daalo|dalo|"
            r"thev|rakho|rakh)\b", positive, re.IGNORECASE) \
            or re.search(
            # "save kar sched24.txt madhe": destination
            # between the save verb and madhe/me.
            r"\bsave\s+(?:kar|karo)\s+"
            r"([\w\u0900-\u097f][\w\u0900-\u097f_-]*"
            r"\.(?:txt|md|csv|docx|xlsx|pdf|json|log|pptx))"
            r"\s+(?:madhe|me|mein)\b", positive,
            re.IGNORECASE)
        _explicit_dest = _dest_m.group(1) if _dest_m else ""
        # Save-to-the-same-file ("summarise report.txt and
        # save to report.txt"): the destination name also
        # appears as the source, so it must be READ first
        # -- excluding it filed goal text over the source
        # unread. A destination named once is not a source.
        # A second mention governed by send/email/delete
        # is the tail's object, not a source ("save to
        # prices.csv and email prices.csv to boss" read
        # prices.csv as a source).
        _dest_mentions = [
            _m for _m in re.finditer(
                r"\b" + re.escape(_explicit_dest) + r"\b",
                positive, re.IGNORECASE)
            if not re.search(
                r"\b(?:send|email|mail|message|delete|"
                r"attach|forward|trash|share)\s+$",
                positive[max(0, _m.start() - 12):_m.start()],
                re.IGNORECASE)
            # File-first delete tail ("ani mag short.md
            # kadhun tak", crazy316): the mention is the
            # delete object, not a second source mention.
            and not re.match(
                r"\s+(?:kadhun\s+(?:tak|taka|de)|delete\s+"
                r"(?:kar|karo|kara)|hata\s+do|mita\s+do|"
                r"kachryat\s+tak|trash\s+madhe|"
                r"pdf\s+madhe\s+badal|che\s+nav)\b",
                positive[_m.end():_m.end() + 24],
                re.IGNORECASE)] if _explicit_dest else []
        _dest_also_source = len(_dest_mentions) >= 2
        if _explicit_dest and not _dest_also_source:
            # A path destination token ("downloads/
            # short.md", "Users/test/short.md") is the
            # destination itself, never a source read;
            # basename filters below compare bare names.
            _all_files = [
                f for f in _all_files
                if "/" not in f or f.rsplit("/", 1)[-1].lower()
                != _explicit_dest.lower()]
        # Extra destinations (crazy334): a second save
        # destination ("save to short.md and brief.md",
        # "...then summarise notes.txt save to brief.md",
        # "short.md ani brief.md madhe save kar") and a
        # rename-tail new name ("che nav final.md kar")
        # are destinations, never sources; one covered
        # deliverable plus an uncovered second is honestly
        # incomplete, never claimed as both done.
        _all_dests = []
        for _dm in re.finditer(
                r"\bsave\s+to\s+([\w-]+\.\w+)"
                r"(?:\s+and\s+([\w-]+\.\w+))?",
                positive, re.IGNORECASE):
            _all_dests += [g for g in _dm.groups() if g]
        for _dm in re.finditer(
                r"\bsave\s+to\s+([\w-]+\.\w+)"
                r"(?:\s+and\s+([\w-]+\.\w+))?",
                text, re.IGNORECASE):
            _all_dests += [g for g in _dm.groups() if g]
        _all_dests += re.findall(
            r"\b([\w-]+\.\w+)\s+(?:madhe|me|mein)\s+save\b",
            text, re.IGNORECASE)
        for _dm in re.finditer(
                r"\b([\w-]+\.\w+)\s+(?:ani|and|aur)\s+"
                r"([\w-]+\.\w+)\s+(?:madhe|me|mein)\s+save\b",
                positive, re.IGNORECASE):
            _all_dests += list(_dm.groups())
        _rename_tail_names = re.findall(
            r"\bnav\s+([\w-]+\.\w+)\s+kar\b",
            positive, re.IGNORECASE)
        # Round17 compound destinations (crazy352): a
        # madhe-destination before a conjunction or at
        # clause end ("short.md madhe ani notes.txt...",
        # "...saransh brief.md madhe") and a second
        # to-destination ("summarise report.txt to
        # short.md and notes.txt to brief.md", "and also
        # notes.txt to brief.md") are destinations, never
        # sources read first.
        _all_dests += re.findall(
            r"\b([\w-]+\.\w+)\s+(?:madhe|me|mein)\s+"
            r"(?:ani|and|aur)\b", text, re.IGNORECASE)
        _all_dests += re.findall(
            r"\b([\w-]+\.\w+)\s+(?:madhe|me|mein)\s*\.?$",
            text.strip(), re.IGNORECASE)
        # Only a file-to-file "notes.txt to brief.md" is
        # a destination; "reply to complaint.txt" and
        # "add a column to data.csv" name sources.
        _to_dests = re.findall(
            r"\b[\w-]+\.\w+\s+to\s+([\w-]+\.\w+)\b",
            text, re.IGNORECASE)
        if len({d.lower() for d in _to_dests}) >= 2 \
                or _explicit_dest:
            _all_dests += _to_dests
        if not _explicit_dest and len(
                {d.lower() for d in _all_dests}) >= 2:
            _explicit_dest = _all_dests[0]
        _extra_dests = {
            d.lower() for d in _all_dests
            if d.lower() != _explicit_dest.lower()}
        _multi_dest = bool(_extra_dests) and bool(
            _explicit_dest)
        _code_files = []
        for _tok in re.findall(
                # Extensionless build files are code identity
                # too (crazy326: Dockerfile/Makefile fix karo
                # planned verify-only; crazy344: Jenkinsfile/
                # Gemfile/SConstruct/.gitignore likewise).
                r"((?:\b(?:Dockerfile|Makefile|Jenkinsfile|"
                r"Vagrantfile|Gemfile|Rakefile|Procfile|"
                r"Brewfile|Podfile|Fastfile|Guardfile|"
                r"Tiltfile|Earthfile|Justfile|SConstruct)\b|"
                r"\.gitignore\b)"
                # Path and .bak identity survive (crazy253:
                # src/app.py and app.py.bak both truncated
                # to app.py, a different file).
                r"|(?:[\w-]+/)*[\w][\w_-]*"
                # Dotted stem identity (crazy271:
                # app.test.py truncated to test.py, a
                # different file).
                r"(?:\.[\w-]+)*"
                r"\.(?:py|pyw|js|ts|tsx|jsx|mjs|cjs|java|c|"
                r"cpp|html|css|scss|yaml|yml|toml|json|rs|"
                r"rb|php|go|vue|kt|swift|dart|hpp|cs|sh|ps1|sql|ipynb|svelte|astro|zig|lua|pl|ex|erl|hs|scala|clj|jl|mm|m|r|mts|cts|pyi|pyx|pxd|nim|cr|sol|move|odin|gleam|ml|fs|fsx|vb|pas|f90|asm|cu|cuh|glsl|wgsl|proto|graphql|gql|prisma|tf|tfvars|hcl|nix|gradle|xml|ini|cfg|conf|d|v|res|re|dhall|h|kts|groovy|exs|sbt|build|bicep|rego|cue|jsonnet|star|bzl)(?:\.bak)?)\b",
                positive, re.IGNORECASE):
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
            r"organising|organizing|cleaning)\b"
            # Plan-first frames: "show me how you would
            # rename...", "rename karaycha plan dakhav, ajun
            # karu nako", "show plan first, move nothing"
            # planned the MOVE itself.
            r"|\bplan\s+(?:dakhav|first)\b"
            r"|\bshow\b[^.]*\bplan\b"
            r"|\bhow you would\b|\bmove nothing\b"
            r"|\bhalvu\s+nako\b"
            r"|\bajun\b[^.]*\bkaru\s+nako\b"
            r"|\bdo not (?:rename|move)\b[^.]*\byet\b",
            text_lower))
        # Previewing produced CONTENT from a named source
        # ("preview the summary of report.txt", "show me a
        # preview of the table from prices.txt", "report.txt
        # cha saransh dakhav aadhi, save karu nako") is
        # read + produce, never save and never read-only
        # claimed as the summary/table itself.
        _preview_srcs = [f for f in _all_files
                         if f.lower()
                         != _explicit_dest.lower()
                         or _dest_also_source]
        if _preview_srcs and re.search(
                r"\bpreview\b|\bdakhav\s+aadhi\b"
                r"|\baadhi\s+dakhav\b", text_lower) \
                and re.search(
                    r"\b(?:summary|table|saransh|saar)\b|सारांश",
                    text_lower) and not has_word(
                    text_lower,
                    ["move", "rename", "delete", "remove",
                     "organise", "organize", "clean",
                     "duplicate", "duplicates"]):
            return [(ToolCapability.READ_FILE, _each,
                     "Read the local file")
                    for _each in _preview_srcs[:4]] + [
                (ToolCapability.GENERATE_TEXT, text,
                 "Produce the result")]
        if _preview_guard and has_word(
                text_lower,
                ["move", "moving", "rename", "renaming", "delete",
                 "deleting", "remove", "organise", "organize",
                 "clean", "duplicate", "duplicates", "files",
                 "photos", "downloads", "folder", "documents",
                 "lavaycha", "halvu", "karaycha"]) \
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

        # Collection / local-state / consequential shapes
        # the word-soup claimed or invented (crazy146):
        # summarising a FOLDER read a file named after the
        # sentence, installed-apps inventory generated
        # prose, screenshot+save filed goal text as an
        # image, broken-link check "checked" links it never
        # visited, and ordering from a list generated text
        # and claimed the order done. No generic capability
        # covers these: say incomplete, act on nothing
        # beyond reading an exact named source. Exact
        # single-file ops and research ABOUT them keep
        # their lanes.
        _src_early = [f for f in (_all_files + _code_files)
                      if f.lower() != _explicit_dest.lower()
                      or _dest_also_source]
        _collection_summary = (
            has_word(text_lower,
                     ["summarise", "summarize", "summary"])
            or "सारांश" in text) and not _src_early and (
            has_word(text_lower,
                     ["folder", "all", "sagle", "sab"])
            or "माझे" in text or "सगळे" in text)
        _installed = bool(re.search(
            r"\binstalled\b[^.]*\b(?:apps?|programs?|"
            r"applications?|software)\b", text_lower)) \
            and has_word(
                text_lower,
                ["list", "show", "what", "which", "sang",
                 "batao", "chi"]) \
            and not has_word(text_lower, ["open", "kholo"])
        _screenshot = has_word(
            text_lower, ["screenshot", "screen grab",
                         "screen capture"])
        # Summarise IS the research-shaped verb here;
        # writing ABOUT a collection stays research.
        if (_collection_summary and not re.match(
                r"\s*(?:write|essay|research|explain)\b",
                text_lower)) or (
                not _research_shaped_early and (
                    _installed
                    or _screenshot)):
            self._decomposition_incomplete = True
            if _screenshot and needs_send:
                # Screenshot+send keeps its gated send
                # step (crazy6); the capture half is
                # the uncovered part.
                return [(ToolCapability.SEND_MESSAGE,
                         "recipient",
                         "Deliver to recipient")]
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        # Summarising a TOPIC into a file ("summarise
        # photosynthesis, save to summary.md") has no
        # source file: the destination phrase was read as
        # a file named after the sentence.
        if _explicit_dest and not _src_early and has_word(
                text_lower,
                ["summarise", "summarize", "translate",
                 "explain", "itinerary", "plan"]) \
                and not _collection_summary \
                and not re.search(
                    # Live news/research summarised into a
                    # file gathers first ("find latest news
                    # about monsoon and summarise save to
                    # news.md" invented the news).
                    r"\b(?:news|batmi|batmya|sanshodhan|"
                    r"research|citations?|sources)\b|संशोधन",
                    text_lower) \
                and "http" not in text_lower:
            return [(ToolCapability.GENERATE_TEXT, positive,
                     "Produce the result"),
                    (ToolCapability.CREATE_FILE, positive,
                     "Save to file")]
        if not _research_shaped_early and _src_early \
                and re.search(
                r"\bbroken links?\b|\blinks?\b[^.]*"
                r"\b(?:working|broken|alive|valid)\b"
                r"|\bcheck\b[^.]*\blinks?\b", text_lower):
            # Verifying links means visiting each one;
            # generating a verdict from the list alone
            # invents the result.
            self._decomposition_incomplete = True
            return [(ToolCapability.READ_FILE,
                     _src_early[0],
                     "Read the local file")]
        if not _research_shaped_early and re.match(
                # A filename stem is not the verb
                # (crazy352: "book.txt madhi
                # anukramanika..." was a booking).
                r"\s*(?:order|book|buy|purchase)"
                r"(?!\.\w+)\b",
                text_lower) and not has_word(
                text_lower,
                ["online", "cheapest", "cheaper", "price",
                 "prices", "sources"]) and not (
                # Ordering ITEMS in a named file by a key
                # into a new file is a sort, not a purchase
                # ("order the items in list.txt by name
                # save to ordered.txt").
                re.match(r"\s*order\b", text_lower)
                and _src_early and _explicit_dest
                and re.search(r"\bby\b", text_lower)):
            # A purchase/booking is consequential work
            # with no generic capability; reading an
            # exact named list first is the honest
            # partial. Live price research keeps the
            # gather-first lane below.
            self._decomposition_incomplete = True
            if _src_early:
                return [(ToolCapability.READ_FILE,
                         _src_early[0],
                         "Read the local file")]
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        # Merge/backup of named files has no generic
        # capability: read the exact sources (never the
        # merge/backup destination), say incomplete, and
        # never let a delete tail ride the uncovered half
        # ("merge a.txt b.txt c.txt save to merged.txt
        # then delete a.txt b.txt c.txt" planned ONLY the
        # delete; "backup report.txt to backup.txt then
        # delete report.txt" likewise).
        if not _research_shaped_early and _src_early \
                and not re.search(
                    # "backup folder" is a destination place,
                    # not the backup verb (crazy253).
                    r"\bbackup\s+folder\b", text_lower) \
                and re.search(
                    # Dotted segment identity (crazy291):
                    # data.backup.csv is a name, not a
                    # backup instruction.
                    r"(?<![\w.])(?:merge|backup)(?![\w.])"
                    r"|\b(?:ekatra|jodun|joda)\b"
                    # Join/split of named files is the same
                    # uncovered shape ("join a.txt and b.txt
                    # save to merged.txt" and "a.txt ani
                    # b.txt ekatra/jodun kar" were verify-
                    # only; "split report.txt into chapters"
                    # likewise, "report.txt che bhag kar
                    # chapters.md madhe save kar" created
                    # the destination unread).
                    r"|\bjoin\b.*?\.\w+\b.*?"
                    r"\b(?:save|to|into)\b.*?\.\w+\b"
                    r"|\bsplit\b.*?\.\w+\b"
                    r"|\bche\s+bhag\b|\bbhag\s+kar\b",
                    text_lower) \
                and not has_word(text_lower,
                                 ["script", "code"]):
            _mb_dest = _explicit_dest
            _mb_m = re.search(
                r"\b(?:into|to)\s+([\w-]+\.\w+)\b",
                text_lower)
            if _mb_m:
                _mb_dest = _mb_m.group(1)
            _mb_srcs = [f for f in _src_early
                        if f.lower() != _mb_dest.lower()]
            self._decomposition_incomplete = True
            if _mb_srcs:
                return [(ToolCapability.READ_FILE, _each,
                         "Read the local file")
                        for _each in _mb_srcs[:4]]
            return [(ToolCapability.VERIFY_GOAL, text,
                     "Verify goal completion")]
        # Extracting a table/data from a NAMED page is
        # navigate + read + produce (+ save), never
        # verify-only and never a search for the URL.
        _url_m = re.search(r"https?://[^\s'\"]+", text)
        if (not _research_shaped_early or re.match(
                r"\s*(?:extract|summarise|summarize)\b",
                text_lower)) and _url_m and has_word(
                text_lower,
                ["extract", "table", "save", "copy",
                 "summarise", "summarize"]):
            caps.append((ToolCapability.NAVIGATE_URL,
                         _url_m.group(0).rstrip(".,;"),
                         "Navigate to the named page"))
            caps.append((ToolCapability.READ_DOM, positive,
                         "Read the named page"))
            caps.append((ToolCapability.GENERATE_TEXT,
                         positive, "Produce the result"))
            if _explicit_dest or has_word(
                    text_lower, ["save", "csv", "file"]):
                caps.append((ToolCapability.CREATE_FILE,
                             positive, "Save to file"))
            return caps
        # Unit conversion is a text transform, unlike
        # format conversion (file->file, honest below):
        # in a document it reads the source and creates
        # the destination, never edits in place.
        # Date-format conversion is the same text transform
        # ("convert 25/12/2026 to ISO date format" planned
        # DELETE_FILE via the noun "format"; in a document
        # it edited the source or filed goal text).
        _date_convert = bool(re.search(
            r"\b(?:convert|change|reformat|badal|badlo)\b"
            r"[^.]*\b(?:dates?|iso|yyyy|dd/mm|mm/dd|"
            r"\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2}|"
            r"\d{1,2}\s+(?:january|february|march|april|may|"
            r"june|july|august|september|october|november|"
            r"december)\s+\d{4})\b"
            r"|\bdates?\b[^.]*\b(?:iso|format)\b[^.]*"
            r"\b(?:badal|convert|change|reformat)\b"
            r"|\b(?:reformat|change)\b[^.]*\bdates?\b"
            # MR/HI deadline/timezone frames, either order
            # ("schedule.txt madhle deadlines IST madhe
            # badal ... save kar" was verify-only), and
            # bare MR date/time questions ("25 December 9am
            # London vel IST madhe kiti hoil sang", "25
            # December 2026 nanter 30 divasanni konti
            # tarikh yeil" likewise).
            r"|\b(?:deadlines?|vel|time)\b[^.]*"
            r"\b(?:ist|pst|est|gmt|utc)\b[^.]*\bbadal\b"
            r"|\bbadal\b[^.]*\b(?:ist|pst|est|gmt|utc)\b"
            r"|\bvel\b[^.]*\b(?:ist|pst|est|gmt|utc)\b"
            r"[^.]*\bkiti\s+hoil\b"
            r"|\b(?:nanter|nantar|baad)\b[^.]*"
            r"\b(?:divasanni|divas|din)\b[^.]*"
            r"\b(?:tarikh|date)\b"
            r"|\bkonti\s+tarikh\b",
            text_lower))
        if not _research_shaped_early and (
                _date_convert or (
                    has_word(text_lower, ["convert"]) and has_word(
                        text_lower,
                        ["miles", "mile", "kilometres",
                         "kilometers", "km", "metres", "meters",
                         "feet", "foot", "inches", "inch", "kg",
                         "grams", "pounds", "lbs", "celsius",
                         "fahrenheit", "litres", "liters",
                         "gallons", "rupees", "dollars", "usd",
                         "inr", "currency", "millilitres",
                         "milliliters",
                         # Timezone conversion is the same
                         # text transform ("convert 3pm IST
                         # to PST" was verify-only).
                         "ist", "pst", "est", "cst", "mst",
                         "gmt", "utc", "cet", "bst",
                         "timezone"]))):
            for _each in _src_early[:4]:
                caps.append((ToolCapability.READ_FILE,
                             _each,
                             "Read the local file"))
            caps.append((ToolCapability.GENERATE_TEXT,
                         text, "Produce the result"))
            if _explicit_dest:
                caps.append((ToolCapability.CREATE_FILE,
                             positive, "Save to file"))
            return caps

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
                or re.search(r"\bremove\b[^.]*\bapp\b(?!\.\w)",
                             text_lower)
                or re.search(r"\bupdate\b[^.]*\bapps?\b",
                             text_lower)
                or re.search(
                    r"\b(?:set|start|create|add)\b[^.]*"
                    r"\b(?:timer|alarm|reminder)\b"
                    r"|\bremind me\b|\btimer for\b"
                    # A file named schedule.txt is a source,
                    # not a scheduling request.
                    r"|\bschedule\b(?!\.\w)"
                    r"|\b(?:monitor|watch)\b[^.]*"
                    r"\b(?:price|alert|drop)"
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
                      if (f.lower() != _explicit_dest.lower()
                          or _dest_also_source)
                      and f.lower() not in _extra_dests
                      and f.lower() not in {
                          d.lower()
                          for d in _rename_tail_names}]
        _live_compare = not _src_files and (
            (has_word(text_lower,
                      ["compare", "comparison", "cheaper",
                       "cheapest", "tulna"])
             and has_word(text_lower,
                          ["online", "sources", "source",
                           "price", "prices", "cheaper",
                           "cheapest", "saath", "sobat"]))
            or re.search(r"\bcompare\s+\w+\s+karo\b", text_lower)
            # Cited research in MR/HI frames ("scooters chi
            # mahiti shodh citations sahit") generated prose
            # with no gathering: citations demand sources.
            or (has_word(text_lower,
                         ["citations", "citation", "cite",
                          "sources"])
                and has_word(text_lower,
                             ["shodh", "mahiti", "tulna",
                              "compare", "research", "find"]))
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
                              "batao", "cheapest", "cheaper"]))
            # Sanshodhan is research in MR/Devanagari
            # frames ("laptops var sanshodhan kar
            # strotansah laptops.md madhe save kar" created
            # the file with no gathering; the Devanagari
            # frame was verify-only).
            or has_word(text_lower, ["sanshodhan"])
            or "संशोधन" in text)
        _live_news = not _src_files and (
            (has_word(text_lower, ["news", "briefing"])
             and has_word(text_lower,
                          ["latest", "today", "aaj", "sources",
                           "briefing", "batao", "find",
                           "summarise", "summarize", "saransh"]))
            # Taaji batmi is latest news in Marathi
            # ("taaji batmi sang" / "batmi shodh monsoon
            # baddal" were verify-only; "...saransh
            # news.md madhe save kar" created it ungathered).
            or has_word(text_lower, ["batmi", "batmya"])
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
            # Generate binds the FULL goal: positive-text
            # stripping dropped the sponsored/wrong-entity
            # veto ("do not use sponsored listings") from
            # the synthesis step itself.
            caps.append((ToolCapability.GENERATE_TEXT, text,
                         "Produce the result"))
            if _explicit_dest or needs_file:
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

        # Formula-ADD and pptx-deck shapes have no generic
        # capability: "put a SUM formula in budget.csv" and
        # "create slides from report.txt, save to deck.pptx"
        # filed goal text as the spreadsheet/deck and claimed
        # done. Read the exact source, say incomplete, create
        # nothing. Verifying a total and outlining to .md
        # keep their lanes below.
        # The formula target file reads as a save-shape
        # destination ("put a SUM formula in budget.csv"),
        # so _src_files excludes it; use every named file.
        _formula_add = bool(_all_files) and bool(re.search(
            r"\b(?:add|put|insert|taka|takun|tako|tak|"
            r"lagao|lagana|lagav)\b[^.]*"
            r"\bformula\b|\bformula\b[^.]*"
            r"\b(?:taka|takun|tak|add|put|insert|lagao|"
            r"lagana|lagav)\b"
            r"|\bsum\s+formula\s+in\b"
            # "spreadsheet ... with a total formula save
            # to expenses.xlsx" filed text as the sheet.
            r"|\bwith\s+(?:a\s+)?(?:total\s+|sum\s+)?"
            r"formula\b", text_lower)) and not \
            has_word(text_lower, ["verify", "check"])
        _pptx_dest = bool(re.search(r"\bpptx\b", text_lower)) \
            and has_word(
                text_lower,
                ["create", "make", "save", "bana", "banav",
                 "slides", "presentation", "deck"]) and not \
            re.match(
                r"\s*(?:read|open|summarise|summarize|"
                r"translate|explain)\b[^.]*\.pptx\b",
                text_lower)
        if _formula_add or _pptx_dest:
            # The destination is never a source to read
            # ("add SUM formula to budget.csv ... save to
            # budget2.csv" read budget2.csv too).
            _formula_srcs = [f for f in _all_files
                             if f.lower()
                             != _explicit_dest.lower()
                             or _dest_also_source]
            for _each in (_formula_srcs if _formula_add
                          else _src_files)[:4]:
                if _pptx_dest and _each.lower().endswith(".pptx"):
                    continue
                caps.append((ToolCapability.READ_FILE, _each,
                             "Read the local file"))
            self._decomposition_incomplete = True
            return caps or [(ToolCapability.VERIFY_GOAL, text,
                             "Verify goal completion")]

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
        # In-place code edit (crazy166): refactor/format/add/
        # remove/rename-inside/change-in and the HI/MR/
        # Devanagari fix verbs edit the named source, so they
        # read it first and edit it -- never verify-only,
        # never DELETE_FILE/MOVE_FILE of the whole file, and
        # never source-work prose ("app.py padho aur bug fix
        # karo" read + generated, the edit vanished).
        _code_ext = (r"(?:py|pyw|js|ts|tsx|jsx|mjs|cjs|java|c|"
                     r"cpp|html|css|scss|yaml|yml|toml|json|"
                     r"rs|rb|php|go|vue|kt|swift|dart|hpp|cs|sh|ps1|sql|ipynb|svelte|astro|zig|lua|pl|ex|erl|hs|scala|clj|jl|mm|m|r|mts|cts|pyi|pyx|pxd|nim|cr|sol|move|odin|gleam|ml|fs|fsx|vb|pas|f90|asm|cu|cuh|glsl|wgsl|proto|graphql|gql|prisma|tf|tfvars|hcl|nix|gradle|xml|ini|cfg|conf|d|v|res|re|dhall|h|kts|groovy|exs|sbt|build|bicep|rego|cue|jsonnet|star|bzl)")
        _code_edit = bool(_code_files) and not _explicit_dest \
            and (has_word(
                text_lower,
                ["fix", "edit", "debug", "correct", "update",
                 "modify", "refactor", "format", "durust",
                 # theek karo is fix karo (crazy271).
                 "durusta", "theek"])
                or any(w in text for w in
                       ("फिक्स", "ठीक", "दुरुस्त"))
                or re.search(
                    r"\badd\b[^.]*\bto\b[^.]*\." + _code_ext
                    + r"\b|\." + _code_ext
                    + r"\b[^.]*\badd\b"
                    r"|\bremove\b[^.]*\bfrom\b[^.]*\."
                    + _code_ext + r"\b|\." + _code_ext
                    + r"\b[^.]*\b(?:remove|hatao)\b"
                    r"|\bchange\b[^.]*\bin\b[^.]*\."
                    + _code_ext + r"\b"
                    # File-first change/badal (crazy217:
                    # "config.json me port change karo" /
                    # "config.json madhe port badal").
                    r"|\." + _code_ext
                    + r"\b[^.]*\b(?:change|badal|badlo)\b"
                    r"|\brename\b[^.]*\bin\b[^.]*\."
                    + _code_ext + r"\b"
                    r"|\brename\s+(?:the\s+)?(?:variable|"
                    r"function|class|method)\b"
                    # HI/MR add/remove/rename-inside and
                    # set-value shapes (crazy253: logging
                    # taka/dalo, bug kadh/nikalo, function
                    # rename kar, port 8080 kar were
                    # verify-only or MOVE_FILE).
                    r"|\." + _code_ext
                    + r"\b[^,;]*\b(?:taka|tak|dalo|daalo|"
                    r"jod|joda)\b"
                    r"|\." + _code_ext
                    + r"\b[^,;]*\b(?:kadh|nikalo|nikal)\b"
                    r"|\b(?:function|variable|class|method)"
                    r"\b[^.]*\brename\b"
                    r"|\." + _code_ext
                    + r"\b[^.]*\b(?:port|setting|value)\b"
                    r"[^.]*\b(?:kar|karo|set)\b",
                    text_lower))
        _create_file_shape = bool(_all_files) and bool(
            re.search(
                r"\b(?:banao|banav|bana|create|make)\b"
                r"|बनाओ|बनव", text_lower)) and not re.search(
                r"\b(?:from|madhun|madhe|summary|saransh|"
                r"table|draft|report|spreadsheet|pdf|"
                # Inventory-of a source is source work,
                # not creating the source ("make an
                # inventory of items.txt save to
                # inventory.md" created over items.txt).
                r"document|markdown|gist|tulna|pivot|"
                r"inventory|anuvad|anuvaad)\b|अनुवाद"
                # Hindi/Marathi source postpositions and a
                # list made from a source (crazy227):
                # "inventory.txt me jo samaan kam hai uski
                # list banao, order mat karo" created over
                # inventory.txt itself because only madhe/
                # madhun excluded the create shape, never
                # me/mein/se/madhil/varun.  A bare named
                # file ("list.txt banao", "notes.txt bana
                # do") has none of these and stays create.
                r"|\b(?:me|mein|se|madhil|varun)\b"
                r"|\blist\b(?!\.\w)[^.]*"
                r"\b(?:se|varun|madhun|from)\b[^.]*\.\w+\b"
                r"|तक्ता|तक्ते|सूची|यादी",
                text_lower)
        _delete_file_shape = bool(_all_files) and bool(
            re.search(
                # Canonical delete verbs (crazy218): the
                # parser canonicalises काढून टाक to kadhun
                # taka and हटाओ/मिटाओ/काढा to hatao/mitao/
                # kadha, so the planner must speak taka/de
                # and remove/hata-do/mita-do too, not only
                # kadhun tak and the raw Devanagari shapes.
                r"\b(?:delete|remove|erase|hatao|hata\s+do|"
                r"mitao|mita\s+do|kadha|"
                r"kadhun\s+(?:tak|taka|de))\b"
                r"|हटाओ|हटा\s+दो|मिटाओ|मिटा\s+दो|काढा"
                r"|काढून\s+(?:टाक|taka)",
                text_lower)) and not re.search(
                r"\b(?:duplicates?|empty|blank)\b",
                text_lower)
        # Delete/send tails parse the goal halves that
        # positive_text keeps: a prohibited tail ("do not
        # delete notes.txt", "delete mat karo", "notes.txt
        # delete karu nako") is stripped from positive, so
        # it can never become a delete step, while a real
        # tail survives in EN/HI/MR word order ("then
        # delete notes.txt", "ani notes.txt delete kar",
        # "phir notes.txt hata do", "notes.txt kadhun
        # tak", "delete it").  The send tail still parses
        # the RAW goal: positive_text strips the
        # conjunction that governs it ("...save to
        # short.md send short.md to mom").
        _raw_goal = text.lower()
        _del_verbs = (
            r"(?:delete|remove|erase|hatao|hata\s+do|"
            r"mitao|mita\s+do|kadha|trash|"
            r"kadhun\s+(?:tak|taka|de))")
        _del_file = (
            r"([\w-]+\.(?:txt|md|pdf|docx|xlsx|csv|pptx|"
            r"log|json))")
        # Verb-first wins over file-first: in "draft
        # email from notes.txt delete other.txt" the
        # file before "delete" is the source, other.txt
        # is the object.  File-first needs its closing
        # kar/karo/kara/do or clause end ("ani notes.txt
        # delete kar", "notes.txt hatao").
        _delete_tail = re.search(
            r"\b" + _del_verbs
            + r"\s+(?:kar\s+|karo\s+|kara\s+)?"
            + _del_file + r"\b", text_lower) or re.search(
            r"\b" + _del_file + r"\s+" + _del_verbs
            + r"(?:\s+(?:kar|karo|kara|karna|do)\b"
            r"|\s*$|\s*[,;])", text_lower) or re.search(
            # Trash tail file-first (crazy334): "ani mag
            # short.md kachryat tak" is the gated delete
            # of the destination, never a source read.
            r"\b" + _del_file
            + r"\s+(?:kachryat\s+tak|trash\s+madhe\s+tak)\b",
            text_lower)
        # Kadha is extraction when the file after it is
        # the save destination ("tarikha kadha dates.txt
        # madhe save kar", "duplicate kadha unique.txt
        # madhe save kar" planned DELETE of the
        # destination). Bare "kadha temp.txt" with no
        # destination stays a delete.
        # Kadha with a source postposition or a content
        # object is extraction, never deleting the source
        # ("meeting.txt madhun action items kadha",
        # "meeting.txt madhle nirnay kadha", "marks.txt
        # madhun table kadha ani marks.csv madhe save
        # kara" planned DELETE of the source; pre-existing
        # on base). Bare "kadha temp.txt" stays delete.
        if re.search(
                r"\b(?:madhun|madhle|madhil|madhe|se|from)\b"
                r"[^;]*\bkadh(?:a|o)?\b"
                r"|\b(?:action items?|table|nirnay|tarikha|"
                r"duplicates?|nave|headings?|deadlines?)\b"
                r"[^;]*\bkadh(?:a|o)?\b|काढा",
                text_lower) and re.search(
                r"\b(?:madhun|madhle|madhil|madhe)\b|मधून|मधील"
                r"|मधले|मधल्या|मध्ये",
                text_lower) and not re.search(
                # A kadha DELETE tail after a covered save
                # ("...short.md madhe save kar ani
                # report.txt kadha") is not extraction:
                # the madhe belongs to the destination,
                # the tail names its file object (crazy261).
                r"\b(?:ani|aur|and|mag|phir|then)\s+"
                r"[\w-]+\.\w+\s+kadh(?:a|o)?\s*\.?$",
                text_lower):
            _delete_file_shape = False
            if _delete_tail and re.search(
                    r"\bkadh(?:a|o)?\b", text_lower):
                _delete_tail = None
        if _delete_tail and _explicit_dest and \
                _delete_tail.group(1).lower() == \
                _explicit_dest.lower() and re.search(
                    r"\bkadh(?:a|o)?\b\s+(?:kar\s+|karo\s+)?"
                    + re.escape(_explicit_dest.lower())
                    + r"\b", text_lower):
            _delete_tail = None
            _delete_file_shape = False
        _delete_it = bool(not _delete_tail and re.search(
            r"\bdelete\s+it\b"
            r"|\buse\s+delete\s+(?:karo|kar)\b"
            r"|\btyala\s+delete\s+kar\b", text_lower))
        _send_tail = None if re.search(
            r"\b(?:do\s+not|don't|never|mat|nako)\b[^,;]*"
            r"\b(?:send|email|message)\b", _raw_goal) \
            else re.search(
            # WhatsApp-it-to is the same gated send tail
            # as email-it-to (crazy316).
            r"\b(?:and|then)\s+(send|email|mail|message|"
            r"whatsapp|telegram|forward)\s+"
            r"(?:[\w-]+\.\w+|it|the\s+summary|summary)?\s*"
            r"to\s+([\w.+-]+@[\w-]+\.[\w.]+|[a-z][a-z ]*?)"
            r"(?:\.|,|$)",
            _raw_goal)
        if not _send_tail:
            # Indic person-first send tail after a covered
            # save ("...save kar ani mag Priya la email
            # kar", crazy316) is the same gated step, with
            # the destination never a source.
            _indic_send = re.search(
                r"\b(?:save|saransh|summary)\b[^;]*"
                r"\b(?:ani|aur|mag|phir)\s+(?:mag\s+|phir\s+)?"
                r"([a-z]+)\s+(?:la|ko)\s+"
                r"(email|message|whatsapp)\s+"
                r"(?:kar|karo|kara)\b"
                # Person-first pathav/bhejo tail
                # (crazy334): "ani Priya la pathav",
                # "aur Priya ko bhejo" gated exact.
                r"|\b(?:ani|aur|mag|phir)\s+(?:mag\s+|"
                r"phir\s+)?([a-z]+)\s+(?:la|ko)\s+"
                r"(pathav|bhejo|bhej)\b"
                # Address-first mail tail (crazy352):
                # "aur rahul@example.com ko mail karo"
                # is the same gated SEND_EMAIL.
                r"|\b(?:ani|aur|mag|phir)\s+(?:mag\s+|"
                r"phir\s+)?([\w.+-]+@[\w-]+\.[\w.]+)\s+"
                r"(?:la|ko)\s+(mail|email)\s+"
                r"(?:kar|karo|kara)\b", _raw_goal)
            if _indic_send and not re.search(
                    r"\b(?:do\s+not|don't|never|mat|nako)\b"
                    r"[^,;]*\b(?:send|email|message)\b",
                    _raw_goal):
                from types import SimpleNamespace as _SNS
                _send_tail = _SNS(group=lambda _i=0,
                    _v=(_indic_send.group(2)
                        or _indic_send.group(4)
                        or _indic_send.group(6)),
                    _r=(_indic_send.group(1)
                        or _indic_send.group(3)
                        or _indic_send.group(5)):
                    _v if _i == 1 else _r if _i == 2
                    else f"{_r} {_v}")
        _send_extracted = bool(re.search(
            r"\bsend\s+them\b|\btyanna\b.*\bpathav\b"
            r"|\bunko\b.*\b(?:bhejo|bhej)\b", _raw_goal)) \
            and not re.search(
                r"\b(?:do\s+not|don't|never)\b[^,;]*\bsend\b"
                r"|\bpathvu\s+nako\b", _raw_goal)
        # Uncovered compound tail after covered source
        # work ("summarise report.txt save to short.md and
        # rename/copy/upload/print short.md...", "ani
        # short.md la final.md naam de"): the rename lane
        # swallowed the summary, upload/print tails were
        # dropped claiming complete, and naam-de read the
        # destination and its new name as sources. The
        # covered half plans, the tail marks incomplete,
        # and files named only inside the tail are never
        # sources. A pure rename/copy has no covered head
        # and keeps its own lane below.
        # Positive text strips the conjunction before the
        # tail, so the tail verb itself is the marker; the
        # covered-head check below keeps a pure rename/
        # copy (no summarise/table head, no destination)
        # in its own lane.
        _tail_m = re.search(
            r"\b(?:rename|copy|upload|print|share)\b"
            r"|\bnaam\s+(?:de|do|dya)\b"
            # Nav-kar rename tail (crazy334): "ani
            # short.md che nav final.md kar" read the new
            # name as a source and claimed complete.
            r"|\bnav\s+[\w-]+\.\w+\s+kar\b"
            # Nav-de/naam-karo rename tails (crazy352):
            # "ani short.md la final.md nav de", "aur
            # short.md ka naam final.md karo" read the
            # new name as a source, claimed complete.
            r"|\bnav\s+(?:de|do|dya)\b"
            r"|\b(?:naam|nav)\s+[\w-]+\.\w+\s+"
            r"(?:karo|kar|kara)\b"
            # HI/MR send tails are the same uncovered
            # shape ("ani short.md Priya la pathav",
            # "aur short.md Priya ko bhej do" dropped the
            # tail / read the destination as a source).
            r"|\b(?:pathav|pathva|bhej|bhejo)\b",
            text_lower)
        # WhatsApp/move/email-a-person tails after the
        # destination are the same uncovered shape
        # (crazy261: "...save to short.md and WhatsApp
        # short.md to Priya", "ani mag short.md Priya la
        # WhatsApp kar", "...and move short.md to archive
        # folder" planned the move whole, "...and email
        # Priya" dropped the tail claiming complete).
        # Searched only after the destination so a draft
        # email head keeps its lane; an email-file-to tail
        # is the gated send step, not uncovered.
        if _explicit_dest:
            _dest_pos = text_lower.find(
                _explicit_dest.lower())
            if _dest_pos >= 0:
                _tail2 = re.search(
                    r"\b(?:whatsapp|move)\b"
                    r"|\bemail\s+(?![\w-]+\.\w+\s+to\b|"
                    r"it\s+to\b|the\s+summary\s+to\b)[a-z]"
                    # Zip/open/ughad/screenshot tails after
                    # the destination (crazy282: "...save to
                    # short.md and zip/open short.md", "ani
                    # mag short.md ughad" read the
                    # destination as a source, "...and take
                    # a screenshot" dropped the tail
                    # claiming complete). Searched only
                    # after the destination, so an open-head
                    # ("open report.txt and summarise it")
                    # keeps its lane.
                    r"|\b(?:zip|compress|archive|open|ughad|"
                    r"kholo|screenshot)\b|उघड|खोलो"
                    # Password-protect / convert-to-pdf
                    # tails after the destination (crazy316)
                    # dropped the tail claiming complete.
                    r"|\b(?:protect|convert|password|encrypt|lock)\b"
                    # Pdf-badal convert tail (crazy334):
                    # "ani short.md pdf madhe badal" read
                    # the destination as a source.
                    r"|\bpdf\s+madhe\s+badal\b"
                    # Docx-badal/drive-var/halav tails
                    # (crazy352) read the destination as
                    # a source or dropped the tail.
                    r"|\b\w+\s+madhe\s+badal\b"
                    r"|\bdrive\s+var\b"
                    r"|\b(?:halav|halva|halavun)\b",
                    text_lower[_dest_pos:])
                if _tail2 and (not _tail_m or
                               _dest_pos + _tail2.start()
                               < _tail_m.start()):
                    from types import SimpleNamespace as _NS
                    _tail_m = _NS(
                        start=lambda _s=_dest_pos
                        + _tail2.start(): _s,
                        group=lambda _i=0, _g=_tail2.group(0):
                        _g)
        # Naam-de/pathav/bhej/WhatsApp name their files
        # BEFORE the verb ("ani short.md la final.md naam
        # de", "ani mag short.md Priya la WhatsApp kar"),
        # so the tail span starts at the conjunction, not
        # at the verb; the same span keeps tail files out
        # of the source list for every tail verb.
        _tail_start = _tail_m.start() if _tail_m else 0
        if _tail_m:
            _conj = list(re.finditer(
                r"\b(?:ani|and|aur|mag|phir|then)\b",
                text_lower[:_tail_m.start()]))
            if _conj:
                _tail_start = _conj[-1].start()
        _tail_uncovered = bool(_tail_m) and bool(
            _explicit_dest) and bool(re.search(
                r"\b(?:summarise|summarize|summary|saransh|"
                r"saar|table|draft|translate|extract)\b",
                text_lower[:_tail_start]))
        _pre_tail = text_lower[:_tail_start] \
            if _tail_uncovered else text_lower
        _work_srcs = list(_src_files)
        if _tail_uncovered:
            _tail_files = {
                f.lower() for f in re.findall(
                    r"\b([\w\u0900-\u097f]"
                    r"[\w\u0900-\u097f_-]*\.(?:txt|md|pdf|"
                    r"docx|xlsx|csv|pptx|log|json))\b",
                    text_lower[_tail_start:])}
            _pre_files = {
                f.lower() for f in re.findall(
                    r"\b([\w\u0900-\u097f]"
                    r"[\w\u0900-\u097f_-]*\.(?:txt|md|pdf|"
                    r"docx|xlsx|csv|pptx|log|json))\b",
                    _pre_tail)}
            _work_srcs = [
                f for f in _src_files
                if f.lower() not in _tail_files
                or f.lower() in _pre_files
                and f.lower() != _explicit_dest.lower()]
            # The destination named in the head is not a
            # source even when the tail repeats it.
            _work_srcs = [
                f for f in _work_srcs
                if f.lower() != _explicit_dest.lower()
                or _dest_also_source]
        if _delete_tail:
            # A file named only as the delete object is
            # not a source ("draft email from notes.txt
            # then delete other.txt" read other.txt too);
            # a source repeated in the tail stays a
            # source ("...delete notes.txt").
            _del_target = _delete_tail.group(1).lower()
            if len(re.findall(
                    r"\b" + re.escape(_del_target) + r"\b",
                    text_lower)) == 1 or (
                    # The destination repeated only as the
                    # delete object ("...save to short.md
                    # ani mag short.md kadhun tak", crazy316)
                    # is never a source to read first.
                    _del_target == _explicit_dest.lower()
                    and not _dest_also_source):
                _work_srcs = [
                    f for f in _work_srcs
                    if f.lower() != _del_target]
        _source_work = bool(_work_srcs) and not _code_edit \
            and not _create_file_shape \
            and (not _delete_file_shape
                 or _delete_tail or _delete_it) \
            and not _format_convert \
            and not has_word(
                _pre_tail,
                ["download", "upload", "rename", "move",
                 "merge", "split", "backup"]) and (
            re.search(r"\b(?:extract|list|get)\b[^.]*"
                      r"\b(?:from|in)\b[^.]*\.\w+\b", text_lower)
            or re.search(r"\b(?:turn|convert)\b.*?\binto\b",
                         text_lower)
            or re.search(r"\boutline\b.*?\bfrom\b", text_lower)
            or re.search(r"\b(?:clean|clean up|dedupe|"
                         r"deduplicate)\b", text_lower)
            # Marathi/Hindi frames of the same transforms:
            # anuvaad (translate), draft bana from a source,
            # action-items kadha -- the source was dropped
            # and a file of goal text created instead.
            or re.search(
                r"\b(?:anuvaad|anuvad|bhashantar|"
                r"action items?)\b|अनुवाद",
                text_lower)
            # Marathi/Hindi extract frames: "marks.txt
            # madhil table kadhun marks.csv madhe save kar"
            # created the csv without reading marks.txt.
            or re.search(
                r"\btable\b[^.]*\b(?:kadhun|kadha|kadho|"
                r"nikalo|nikalna)\b"
                r"|\b(?:kadhun|kadha)\b[^.]*\btable\b"
                r"|\b(?:madhil|madhun|madhe)\b[^.]*\btable\b",
                text_lower)
            # Spreadsheet total verification in MR/HI frames:
            # "budget.csv madhil total barobar ahe ka check
            # kar" was verify-only; reading it is the work.
            or re.search(
                r"\btotals?\b[^.]*\b(?:check|verify|barobar|"
                r"sahi|theek)\b"
                r"|\b(?:check|verify)\b[^.]*\btotals?\b"
                r"|\b(?:madhil|cha|chi|ka|ke)\s+totals?\b",
                text_lower)
            or (re.search(r"\bdraft\b", text_lower)
                and re.search(
                    r"\b(?:madhun|madhe|bana|banav|banao|"
                    r"cha|chi)\b", text_lower))
            # Transform INTO a new file (proofread/shorten/
            # expand/reverse-lines + explicit destination)
            # reads + generates + creates; it edited the
            # source in place or filed the goal text, and
            # the destination never appeared. Without a
            # destination, in-place/report lanes below keep
            # their pinned shapes.
            or (bool(_explicit_dest) and re.search(
                r"\b(?:proofread|shorten|expand|reverse|"
                r"grammar check|spell check)\b", text_lower))
            or re.search(r"\b(?:shorten|expand)\b", text_lower)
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
                r"\b(?:padho|banao|bana|nikalo|varun|banav|"
                r"abhyasacha)\b", text_lower)
            or any(w in text for w in
                   ("वाच", "काढ", "मधून", "सेव्ह", "सारांश"))
            # Round8 source shapes the word-soup dropped or
            # filed unread: key-point/condense summary,
            # MR/HI kadh/nikalo extraction of any named
            # content (phone numbers, nirnay, deadlines,
            # headings, nave), list-decisions/headings,
            # pull-out, which-is-longer compare, bullet/
            # table/case/clock conversion into a new file,
            # add-a-column, berij/add-up verification, and
            # spelling/grammar/vyakaran fixing INTO a new
            # file (in-place fixing keeps its edit lane).
            or re.search(
                r"\b(?:key points?|main points?|mukhya mudde|"
                r"condense|tl\s*;?\s*dr)\b", text_lower)
            or re.search(
                r"\b(?:kadh|kadha|kadho|kadhun|nikalo|"
                r"nikalna)\b", text_lower)
            or re.search(
                r"\blist\b[^.]*\b(?:decisions|headings|"
                r"names|dates|deadlines|owners)\b"
                r"|\b(?:decisions|headings|deadlines)\b[^.]*"
                r"\bfrom\b[^.]*\.\w+\b"
                r"|\bpull out\b|\bheadings\b", text_lower)
            or re.search(
                r"\bwhich\b.*?\b(?:longer|bigger|"
                r"cheaper|shorter|larger|smaller)\b",
                text_lower)
            or (bool(_explicit_dest) and re.search(
                r"\bconvert\b.*?\b(?:bullet|uppercase|"
                r"lowercase)\b|\b(?:uppercase|lowercase)\b"
                r"|\b12\s*hour\b|\b24\s*hour\b"
                r"|\bbadal\b[^.]*\b(?:table|bullet|format)\b"
                r"|\btable\b[^.]*\bbadal\b"
                r"|\bvel\b[^.]*\bformat\b[^.]*\bbadal\b"
                r"|\badd\b[^.]*\bcolumn\b"
                r"|\bcolumn\b[^.]*\b(?:tak|taka|add)\b"
                r"|\b(?:spelling|vyakaran|grammar)\b",
                text_lower))
            or re.search(r"\bberij\b|\badd up\b",
                         text_lower)
            # Round9: HI/MR summary nouns ("report.txt ka
            # saar teen binduon me likho save karo teen.md
            # me", "report.txt cha saransh fakt 50 shabdat
            # liha ani saransh.md madhe save kar" created
            # the destination without reading the source),
            # table/inventory making, badal into a named
            # destination, same-file sort, and draft-from
            # with a consequential tail.
            or re.search(r"\b(?:saransh|saar)\b", text_lower)
            or re.search(
                r"\b(?:make|bana|banav|banao)\b[^.]*\btable\b"
                r"|\btable\b[^.]*\b(?:bana|banav|banao)\b"
                r"|\blist\b[^.]*\b(?:every|all|sagle|sab)\b"
                r"[^.]*\b(?:in|from|madhil|madhe)\b[^.]*\.\w+\b"
                r"|\binventory\b", text_lower)
            or (bool(_explicit_dest) and re.search(
                r"\b(?:badal|badla|badlo)\b"
                r"|\bconvert\b.*\btable\b",
                text_lower))
            # Round11 source shapes created unread, edited
            # in place, or verify-only: distil into a
            # destination, MR ordering (kramane lava /
            # kimmatinusar lava), order-by into a new
            # file, duplicate-line removal and line
            # numbering INTO a new file (never edit the
            # source), and replace-in-source saved to a
            # new file.
            or re.search(
                r"\b(?:distil|distill)\b"
                r"|\b(?:kramane|kimmatinusar|kramanusar)\b"
                r"|\border\b[^;]*\bby\b[^;]*\b(?:price|"
                r"name|date|size)\b"
                r"|\bduplicate\b[^.]*\blines?\b"
                r"|\bnumber\b[^.]*\blines?\b"
                r"|\blines?\b[^.]*\bnumber(?:ed|ing)?\b",
                text_lower)
            or (bool(_explicit_dest) and re.search(
                r"\breplace\b[^.]*\bin\b[^.]*\.\w+\b",
                text_lower))
            or re.search(
                r"\bsort\b.*\b(?:in\s+place|tyach\s+file|"
                r"wahi\s+file|same\s+file)\b"
                r"|\b(?:tyach|wahi|same)\s+file\b.*"
                r"\bsave\b", text_lower)
            or (re.search(
                    r"\b(?:draft|write|compose)\b", text_lower)
                and re.search(
                    r"\b(?:varun|from|se|madhun)\b[^.]*\.\w+\b",
                    text_lower))
            # Round10 source shapes the word-soup created
            # unread or dropped: summary/gist nouns in
            # EN/HI frames ("executive summary of
            # report.txt save as exec.md", "aaj report.txt
            # ka summary...", "gist of report.txt"),
            # chhota/lahan condense, tabulate/pivot/tulna/
            # takta tables, pdf/document bana, markdown
            # convert/badlo into a named destination,
            # shuddhalekhan proofread, count-words/shabd
            # moza, and deadline/mention source questions
            # in MR/HI/Devanagari frames.
            or re.search(
                # Not a destination filename ("save to
                # summary.txt" rerouted a spaced source
                # name into the unspaced source list).
                r"\b(?:summary|gist)\b(?!\.\w)", text_lower)
            or re.search(
                r"\b(?:chhota|chhoti|lahan)\b[^.]*"
                r"\b(?:karke|karun|kar|karo)\b", text_lower)
            or re.search(
                r"\b(?:tabulate|pivot|tulna|shuddhalekhan)\b"
                r"|तक्ता|तक्ते|शुद्धलेखन", text_lower)
            or re.search(
                r"\b(?:pdf|document|docx|spreadsheet)\b"
                r"[^.]*\b(?:bana|banav|banao)\b"
                r"|\b(?:bana|banav|banao)\b[^.]*"
                r"\b(?:pdf|document)\b", text_lower)
            or (bool(_explicit_dest) and re.search(
                r"\b(?:convert|badal|badlo|badla)\b.*?"
                r"\b(?:markdown|table|bullet|format)\b"
                r"|\bmarkdown\b.*?"
                r"\b(?:badal|badlo|badla|convert)\b",
                text_lower))
            or re.search(
                r"\bcount\b[^.]*\b(?:words?|lines?|"
                r"characters?)\b"
                r"|\bshabd\b[^.]*\b(?:moza|moj|count)\b"
                r"|\b(?:moza|moj)\b[^.]*\bshabd\b",
                text_lower)
            or re.search(
                r"\bdeadlines?\b[^.]*\b(?:kontya|konte|"
                r"konti|kya|kaun)\b"
                r"|\b(?:kontya|konte|kya)\b[^.]*"
                r"\bdeadlines?\b|मुदती"
                r"|\bmention\b|\baahet\s+ka\b",
                text_lower)
            # Round12 source shapes created unread, edited
            # in place, web-searched, or verify-only:
            # abridge/short-version, sope/aasan/Devanagari
            # sopya shabdat simplify, yadi-tapasni
            # checklist, alphabetise, trim/longest-line/
            # count-sentences/vakya-moza into a new file
            # (never edit/search instead), Devanagari
            # bhashantar, aupcharik formal rewrite.
            or re.search(
                r"\b(?:abridge|short\s+version|alphabetise|"
                r"alphabetize|tapasni|aupcharik)\b"
                r"|\b(?:sope|aasan|asaan)\s+"
                r"(?:shabdat|shabdon)\b"
                r"|\blongest\s+line\b"
                r"|\bcount\s+(?:sentences?|paragraphs?)\b"
                r"|\bvakya\b[^.]*\b(?:moza|moj|count)\b"
                r"|\b(?:moza|moj)\b[^.]*\bvakya\b"
                r"|सोप्या\s+शब्दात|भाषांतर|रूपांतर",
                text_lower)
            or (bool(_explicit_dest) and re.search(
                r"\btrim\b", text_lower))
            # Round13 source shapes created unread:
            # parichhed/akshare/shabda moza counts,
            # mothya/lahan aksharat case, word frequency,
            # first/last-lines, bullet-mudde, nikal-kar
            # extraction, satha-yadi/stock-suchi inventory
            # and takta-kar table into a new file.
            or re.search(
                r"\b(?:parichhed|akshare|akshar|shabda|"
                r"shabd|oli)\b[^.]*\b(?:moza|moj|count)\b"
                r"|\b(?:moza|moj)\b[^.]*\b(?:parichhed|"
                r"akshare|shabda|oli)\b"
                r"|\b(?:mothya|lahan|bade|chhote)\s+"
                r"akshar\w*\b|मोठ्या\s+अक्षरात|लहान\s+अक्षरात"
                r"|\bword\s+frequency\b"
                r"|\b(?:first|last)\s+(?:\w+\s+)?lines?\s+"
                r"of\b"
                r"|\b(?:pahilya|shevatchya|shevatchi)\b"
                r"[^.]*\boli\b"
                r"|\bbullet\s+points?\b[^.]*\bfrom\b"
                r"|\b(?:che|ke|cha)\s+mudde\b"
                r"|\bnikal\s+kar\b"
                r"|\b(?:satha|stock)\b[^.]*\b(?:yadi|suchi|"
                r"list)\b",
                text_lower)
            or (bool(_explicit_dest) and re.search(
                r"\b(?:takta|yadi|suchi)\b|तक्ता|यादी|सूची",
                text_lower))
            # Round14 noun deliverables from a named
            # source (crazy299): shabdasuchi/glossary,
            # index-of, timeline/kalrekha, table-of,
            # keywords/mukhya-shabda, dates-from created
            # the destination unread.
            or (bool(_explicit_dest) and re.search(
                r"\b(?:glossary|shabdasuchi|timeline|"
                r"kalrekha|keywords?)\b"
                r"|\bindex\s+of\b|\btable\s+of\b"
                r"|\bmukhya\s+shabda\b"
                r"|\bdates?\s+from\b"
                r"|शब्दसूची|कालरेखा|दुवे"
                # Round15 noun deliverables (crazy316):
                # varnanukramane sort, vegle-shabda/
                # unique-words, sankshipta/abbreviations,
                # kruti-mudde, dhoke/risks, fayde-tote/
                # pros-and-cons, nirnay, udaharane/
                # examples created the destination unread.
                r"|\b(?:varnanukramane|sankshipta|dhoke|"
                r"nirnay|udaharan\w*|abbreviations?|"
                r"risks?|examples?)\b"
                r"|\b(?:kruti\s+mudde|fayde\s+tote|"
                r"vegle\s+shabda|unique\s+words?|"
                r"pros\s+(?:and\s+)?cons)\b"
                # Round16 noun deliverables (crazy334):
                # shirshak/footnotes/taltipe/bibliography/
                # captions/shirshake/dialogues/sanvad/
                # ingredients/sahitya/tappe/mudati/
                # contacts/sampark/amounts/rakma/sopa-
                # shabdat created the destination unread.
                r"|\b(?:shirshak\w*|footnotes?|taltipe|"
                r"bibliography|captions?|dialogues?|"
                r"sanvad|ingredients?|sahitya|tappe|"
                r"mudati|contacts?|sampark|amounts?|"
                r"rakma|steps)\b"
                r"|\bsopa\s+shabdat\b"
                # Round17 noun deliverables (crazy352):
                # appendix/parishisht/index/anukramanika/
                # checklist/quotes/suvichar/names/nave/
                # tarkha/phone-kramank/patte/prashna/
                # uttare/sutre/vyakhya/nishkarsh/
                # prastavana/table/chart/aakadevari/
                # shabdakosh/sandarbha/abstract created
                # the destination unread.
                r"|\b(?:appendix|parishisht|anukramanika|"
                r"checklist|quotes?|suvichar|names|nave|"
                r"tarkha|patte|prashna|uttare|sutre|"
                r"vyakhya|nishkarsh|prastavana|chart|"
                r"aakadevari|shabdakosh|sandarbha|"
                r"references|abstract|addresses|"
                r"questions|answers|formulas|"
                r"definitions|conclusion|introduction)\b"
                r"|\b(?:index|table)\s+from\b"
                r"|\bphone\s+(?:numbers?|kramank)\b",
                text_lower))
            or (_tail_uncovered and re.search(
                r"\b(?:summarise|summarize)\b", _pre_tail))
            # Round17 two-deliverable compound with no
            # summary noun ("donhi files veglya save kar
            # report.txt short.md madhe ani notes.txt
            # brief.md madhe") created one file unread.
            or (_multi_dest and re.search(
                r"\b(?:save|summarise|summarize|saransh)\b",
                text_lower)))
        _same_file_dest = bool(re.search(
            r"\b(?:in\s+place|tyach\s+file|wahi\s+file|"
            r"same\s+file)\b", text_lower))
        # In-place edit shapes with no destination edit
        # the exact source (crazy334: bold/italic/thalk/
        # tirke, number-list/kramankit, duplicate-lines
        # kadha/hatao, sort-lines/kramane-lava,
        # capitalise/mothya-aksharat planned generate-only
        # or verify-only, never the edit). With a
        # destination the read+create lane below keeps it.
        _edit_shape16 = bool(re.search(
            r"\b(?:bold|italicise|italicize|thalk|tirke|"
            r"kramankit)\b"
            r"|\bnumber\s+(?:the\s+)?(?:list|lines?)\b"
            r"|\blist\s+ko\s+number\b"
            r"|\bduplicate\s+(?:lines?|oli)\b"
            r"|\bsort\s+lines?\b|\boli\s+kramane\s+lava\b"
            r"|\bcapitalise\b|\bcapitalize\b"
            r"|\bshirshak\w*\s+mothya\s+aksharat\b"
            # Round17 edit shapes (crazy352): underline/
            # centre/right-align/font-size/page-numbers/
            # header/blank-lines/rikamya-oli/trailing-
            # spaces/tabs/lowercase/title-case/bullet/
            # indent were verify-only, generate-only, or
            # a whole-file DELETE.
            r"|\b(?:underline|adhorekhith|centre|center|"
            r"madhyabhagi|indent)\b"
            r"|\bright\s+align\b|\bujvya\s+bajula\b"
            r"|\bfont\s+size\b|\bakshar\s+aakar\b"
            r"|\bpage\s+numbers?\b|\bpan\s+kramank\b"
            r"|\bheader\b|\bshirshak\s+patti\b"
            r"|\bblank\s+lines?\b|\brikamya\s+oli\b"
            r"|\btrailing\s+spaces?\b"
            r"|\bshevtche\s+rikame\b"
            r"|\btabs?\b[^.]*\bspaces?\b"
            r"|\bspaces?\b[^.]*\btabs?\b"
            r"|\blowercase\s+(?:the\s+)?(?:headings?|"
            r"title|text)\b"
            r"|\blahan\s+aksharat\b"
            r"|\btitle\s+case\b"
            # Bullet-points as a summary length ("in 3
            # bullet points, do not save") is not an edit.
            r"|\bbullet\s+points?\s+to\b"
            r"|\bbullet\s+kar\b"
            r"|\byadi\s+bullet\b"
            r"|\bparichhed\s+aat\b",
            text_lower))
        if _edit_shape16 and _work_srcs \
                and not _explicit_dest:
            return [(ToolCapability.READ_FILE, _work_srcs[0],
                     "Read the local file"),
                    (ToolCapability.GENERATE_TEXT, text,
                     "Produce the result"),
                    (ToolCapability.EDIT_FILE, _work_srcs[0],
                     "Edit the requested file")]
        if _source_work and not (
                has_word(text_lower, ["delete"])
                and not _explicit_dest
                and not _delete_tail
                and not _delete_it):
            if len(_work_srcs) > 8 or _multi_dest:
                # Source cap / second deliverable
                # (crazy334): reading eight of nine named
                # sources, or one of two destinations,
                # claimed complete.
                self._decomposition_incomplete = True
            for _each in _work_srcs[:8]:
                caps.append((ToolCapability.READ_FILE, _each,
                             "Read the local file"))
            # Full goal binds preservation constraints
            # ("nave ani ank badlu nako") that positive-text
            # stripping would drop from the transform.
            caps.append((ToolCapability.GENERATE_TEXT, text,
                         "Produce the result"))
            if _explicit_dest or _same_file_dest:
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
            # Consequential tails are planned gated steps in
            # order, never silently dropped ("make table
            # from prices.txt save to prices.csv and email
            # prices.csv to boss" read the destination and
            # claimed complete with no send; "draft email
            # from notes.txt then delete notes.txt" likewise
            # dropped the delete). Sending to addresses
            # extracted from the source names no exact
            # recipient set here: honestly incomplete, no
            # send step invented.
            if _tail_uncovered and not _send_tail:
                # Rename/copy/upload/print tail has no
                # bound generic step here: honestly
                # incomplete, never claimed done. A bound
                # gated send tail (whatsapp/email person,
                # crazy316) is planned below, not dropped.
                self._decomposition_incomplete = True
            if _send_extracted:
                self._decomposition_incomplete = True
            elif _send_tail:
                _tail_cap = ToolCapability.SEND_EMAIL \
                    if _send_tail.group(1) in ("email", "mail") \
                    else ToolCapability.SEND_MESSAGE
                caps.append((_tail_cap,
                             _send_tail.group(2).strip(),
                             "Deliver to recipient"))
            elif needs_send and _compound_send:
                caps.append((ToolCapability.SEND_MESSAGE,
                             "recipient", "Deliver to recipient"))
            if _delete_tail:
                caps.append((ToolCapability.DELETE_FILE,
                             _delete_tail.group(1),
                             "Delete the requested file"))
            elif _delete_it and _work_srcs:
                # "delete it" after source work names the
                # source just read, never a file called it.
                caps.append((ToolCapability.DELETE_FILE,
                             _work_srcs[0],
                             "Delete the requested file"))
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
                        if f.lower() != _explicit_dest.lower()
                        or _dest_also_source]
            if _sources:
                for _each in _sources[:8]:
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
        # Download+open is not a local read (the download
        # step vanished); a downloads/ path or downloads
        # folder destination is not the download verb.
        # A terminal compound's file tail keeps the
        # compound lane (crazy237: "terminal me git status
        # chalao aur notes.txt kholo" read a merged target
        # and lost the exact RUN_COMMAND).
        if _file_m and not _save_shape and not _device_search \
                and not re.search(
                    r"\b(?:terminal|shell|console)\b[^.]*"
                    r"\b(?:chalao|chalav)\b", text_lower) \
                and (_search_in_file or has_word(
                text_lower,
                ["read", "open", "find", "summarise",
                 "summarize", "show", "translate", "count",
                 "vach", "padho", "वाच", "वाचा",
                 "पढ़ो", "पढ़ें", "पढो",
                 # Open-a-named-file in HI/MR (crazy237:
                 # "notes.txt kholo/ughad" was verify-only
                 # while "open notes.txt" read exactly).
                 "kholo", "ughad", "खोलो", "उघड",
                 # Spell-checking a named file reads it and
                 # reports, never a web search and never
                 # verify-only ("spell check notes.txt").
                 # Grammar-check / proofread is the same
                 # read-and-report shape.
                 "spell", "spelling", "grammar",
                 "proofread", "vyakaran", "durust",
                 "durusta", "दुरुस्त"])
                # Counting inside a named file is a local
                # read ("how many lines in notes.txt"
                # searched the web for the sentence).
                or re.search(
                    r"\bhow many\s+(?:lines|words|pages|"
                    r"characters)\b", text_lower)) \
                and not (has_word(
                text_lower, ["create", "write", "type",
                             "typing", "rename",
                             "move", "copy"])
                # A delete TAIL after the transform+save
                # ("summarise report.txt and delete
                # report.txt after saving to short.md")
                # plans in order below; a bare delete of
                # the named file keeps its delete lane.
                or (has_word(text_lower, ["delete"])
                    and not _delete_tail
                    and not _delete_it)) \
                and not re.search(
                    r"\bdownload\b(?!\s*(?:/|folder))",
                    text_lower) \
                and not (has_word(text_lower, ["save"])
                         and not has_word(
                             text_lower,
                             ["summarise", "summarize",
                              "summary", "translate",
                              "explain"])):
            # Every named source is read, not just the
            # first ("summarise notes.txt and ideas.txt"
            # summarised one and claimed both); an explicit
            # destination is never a source. A Devanagari
            # read-only frame (फक्त वाच) reads exactly.
            _read_srcs = [f for f in _all_files
                          if f.lower()
                          != _explicit_dest.lower()
                          and f.lower() not in _extra_dests
                          and f.lower() not in {
                              d.lower() for d in
                              _rename_tail_names}] \
                or [_file_name]
            if len(_read_srcs) > 8 or _multi_dest:
                self._decomposition_incomplete = True
            if _delete_tail:
                # A file named only as the delete object
                # is not read as a second source.
                _del_target = _delete_tail.group(1).lower()
                if len(re.findall(
                        r"\b" + re.escape(_del_target)
                        + r"\b", text_lower)) == 1 \
                        and len(_read_srcs) > 1:
                    _read_srcs = [
                        f for f in _read_srcs
                        if f.lower() != _del_target]
            if len(_read_srcs) == 1 and _file_name.lower(
            ).endswith(_read_srcs[0].lower()):
                _read_srcs = [_file_name]
            for _each in _read_srcs[:8]:
                caps.append((ToolCapability.READ_FILE,
                             _each,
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
            if (has_word(text_lower, ["explain", "describe",
                                     "answer", "count", "spell",
                                     "spelling", "grammar",
                                     "proofread"]) or re.search(r"\b(?:find|extract|list)\b[^.]*\b(?:in|from)\b[^.]*\.\w+\b", text_lower)) \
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
                                     "replace", "durust",
                                     "durusta", "दुरुस्त"]) \
                    or (has_word(text_lower, ["theek"])
                        and has_word(
                            text_lower,
                            ["spelling", "vyakaran",
                             "grammar", "spell"])):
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
            # Compound send/delete tails after the save are
            # gated steps in order, never dropped while
            # claiming complete ("summarise report.txt save
            # to short.md and send short.md to mom").
            if _send_extracted:
                self._decomposition_incomplete = True
            elif _send_tail:
                _tail_cap = ToolCapability.SEND_EMAIL \
                    if _send_tail.group(1) in ("email", "mail") \
                    else ToolCapability.SEND_MESSAGE
                caps.append((_tail_cap,
                             _send_tail.group(2).strip(),
                             "Deliver to recipient"))
            if _delete_tail:
                caps.append((ToolCapability.DELETE_FILE,
                             _delete_tail.group(1),
                             "Delete the requested file"))
            elif _delete_it and _read_srcs:
                caps.append((ToolCapability.DELETE_FILE,
                             _read_srcs[0],
                             "Delete the requested file"))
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
                and (_code_edit or has_word(
                    text_lower,
                    ["read", "open", "padho", "vach", "show",
                     "वाच", "वाचा", "पढ़ो", "पढ़ें", "पढो"])):
            # Every named code file is read/edited, not
            # just the first (crazy253: "app.py aur
            # main.py fix karo" claimed both, edited one).
            for _code_name in _code_files[:4]:
                caps.append((ToolCapability.READ_FILE,
                             _code_name,
                             "Read the source file"))
                if _code_edit:
                    caps.append((ToolCapability.EDIT_FILE,
                                 _code_name,
                                 "Edit the requested file"))
            if re.search(
                    r"\b(?:run|chalao|chalav|execute)\b[^.]*"
                    r"\b(?:tests?|pytest|jest|vitest|mocha)\b"
                    r"|\b(?:tests?|pytest)\b[^.]*"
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
            r"\b([\w][\w ._-]*\.(?:py|pyw|js|ts|tsx|jsx|"
            r"mjs|cjs|java|c|cpp|html|css|scss|json|yaml|"
            r"yml|toml|rs|rb|php|go|vue|kt|swift|dart|hpp|cs|sh|ps1|sql|ipynb|svelte|astro|zig|lua|pl|ex|erl|hs|scala|clj|jl|mm|m|r|mts|cts|pyi|pyx|pxd|nim|cr|sol|move|odin|gleam|ml|fs|fsx|vb|pas|f90|asm|cu|cuh|glsl|wgsl|proto|graphql|gql|prisma|tf|tfvars|hcl|nix|gradle|xml|ini|cfg|conf|d|v|res|re|dhall|h|kts|groovy|exs|sbt|build|bicep|rego|cue|jsonnet|star|bzl))\b",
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
        _move_op = (has_word(text_lower, ["move", "rename"])
                    and not re.search(
                        r"\bto\s+(?:the\s+)?trash\b",
                        text_lower)) or (
            bool(_file_m) and (
                # Marathi nav is the same rename shape
                # (crazy237: "notes.txt che nav todo.txt
                # kar" was verify-only).
                (has_word(text_lower, ["naam", "nav", "नाव"])
                 and len(
                    re.findall(
                        r"\b[\w-]+\.(?:txt|md|pdf|docx|xlsx|"
                        r"csv|pptx|log|json)\b", positive,
                        re.IGNORECASE)) >= 2)
                or re.search(
                    r"\b(?:folder|documents?|downloads?|"
                    r"desktop)\b[^.]*\b(?:mein|me|mai|"
                    r"madhe|मध्ये)\b"
                    r"[^.]*\b(?:daalo|dalo|daal|bhejo|"
                    r"bhej|rakho|rakh|pathav|pathva|"
                    r"tak|thev|move|halv|halav|halva)\b"
                    r"|\b(?:mein|me|mai|madhe)\s+(?:daalo|"
                    r"dalo|bhejo|rakho|pathav|thev|move|"
                    r"halv|halav)\b"
                    r"[^.]*\bfolder\b"
                    # Folder destination with move verb in
                    # any order (crazy253).
                    r"|\bfolder\b[^.]*\b(?:move|halv|"
                    r"halav|rakho|thev)\b",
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
        # Exact named-file delete/create/write-in shapes
        # (crazy217): the delete target was the whole goal,
        # Devanagari delete/create clarified, and writing
        # into a named file was verify-only. Read first
        # before editing existing content.
        if _file_m and re.search(
                # Canonical delete verbs (crazy218): the
                # parser canonicalises काढून टाक to kadhun
                # taka and हटाओ/मिटाओ/काढा to hatao/mitao/
                # kadha, so the planner must speak taka/de
                # and remove/hata-do/mita-do too, not only
                # kadhun tak and the raw Devanagari shapes.
                r"\b(?:delete|remove|erase|hatao|hata\s+do|"
                r"mitao|mita\s+do|kadha|trash|"
                r"kadhun\s+(?:tak|taka|de)|"
                r"kachryat\s+tak)\b"
                r"|हटाओ|हटा\s+दो|मिटाओ|मिटा\s+दो|काढा"
                r"|काढून\s+(?:टाक|taka)",
                text_lower) and not re.search(
                r"\b(?:duplicates?|empty|blank)\b",
                text_lower) and not re.search(
                # A compound's delete tail keeps the
                # compound lane (crazy138), never swallows
                # the terminal/read head.
                r"\b(?:terminal|shell|console|chalao|"
                r"chalav)\b|\b(?:aur|ani|and|then|phir)\b"
                r"[^.]*\b(?:delete|hatao)\b",
                text_lower):
            caps.append((ToolCapability.DELETE_FILE,
                         _file_name,
                         "Delete the requested file"))
            return caps
        if _create_file_shape:
            caps.append((ToolCapability.CREATE_FILE,
                         _file_name,
                         "Create the requested file"))
            return caps
        if _file_m and re.search(
                r"\b(?:likho|liha|likha)\b|लिहा|लिखो",
                text_lower) and not _explicit_dest:
            caps.append((ToolCapability.READ_FILE,
                         _file_name,
                         "Read the local file"))
            caps.append((ToolCapability.EDIT_FILE,
                         _file_name,
                         "Edit the requested file"))
            return caps
        # Edit/append a named file IS EDIT_FILE (the generic
        # capability exists); it fell through to verify-only
        # incomplete while create/read/move all planned.
        if _file_m and (has_word(
                text_lower, ["edit", "append", "update",
                             "modify", "fix", "correct",
                             "replace",
                             # Emptying edits in place
                             # (crazy253).
                             "khali", "rikami", "rikama",
                             "saaf"]) or (
                has_word(text_lower, ["add"])
                and re.search(r"\bto\s+(?:the\s+)?"
                              + re.escape(
                                  _file_name),
                              positive, re.IGNORECASE))
                # Add-into-a-named-file in HI/MR (crazy237:
                # "notes.txt me hello add karo" / "madhe
                # hello jod" was verify-only while the
                # append spelling edited exactly).
                or re.search(
                    re.escape(_file_name.lower())
                    + r"\s+(?:me|mein|madhe)\b"
                    # taka/dalo put into the file too
                    # (crazy271: data.csv madhe row taka).
                    r"[^.]*\b(?:add|jod|joda|jodo|taka|tak|"
                    r"dalo|daalo)\b"
                    r"|" + re.escape(_file_name.lower())
                    + r"\s+(?:मध्ये|में)(?=\s)[^.]*"
                    r"(?:जोड|add)",
                    text_lower)
                # Indic change-inside and in-file change
                # edit the exact named file (crazy282:
                # "report.txt madhe colour badlun color
                # kar", "report.txt me colour ko color se
                # badlo", Devanagari badlun, "in report.txt
                # change the heading...", "change the
                # heading in report.txt..." were verify-
                # only). A named destination is the
                # read+create source lane above, never an
                # in-place edit.
                or (not _explicit_dest and re.search(
                    re.escape(_file_name.lower())
                    + r"\s+(?:madhe|me|mein)\b[^.]*"
                    r"\b(?:badlun|badal|badlo|badla)\b"
                    # Section/paragraph twin (crazy334):
                    # "notes.txt chya dusrya vibhagat Pune
                    # badlun Nashik kar" was verify-only.
                    r"|" + re.escape(_file_name.lower())
                    + r"\b[^.]*\b(?:vibhagat|parichhedat|"
                    r"section|paragraph)\b[^.]*"
                    r"\b(?:badlun|badal|badlo)\b"
                    r"|" + re.escape(_file_name.lower())
                    + r"\s+(?:मध्ये|में)(?=\s)[^.]*"
                    r"(?:बदलून|बदलो|बदला)"
                    r"|\bin\s+"
                    + re.escape(_file_name.lower())
                    + r"\b[^.]*\bchange\b"
                    r"|\bchange\b[^.]*\bin\s+"
                    + re.escape(_file_name.lower()) + r"\b",
                    text_lower))):
            # Read before editing existing content
            # (crazy271: README.md update kar edited a
            # file never read).
            caps.append((ToolCapability.READ_FILE,
                         _file_name,
                         "Read the local file"))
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
        # optional here; Hinglish/Marathi/Devanagari run frames
        # ("terminal me git status chalao", "git status
        # terminal me chalao", "टर्मिनल मध्ये git status
        # चालव") name the same exact command. Extraction runs
        # on the raw goal first (crazy166): positive_text
        # rewrote a quoted semicolon ("echo 'a; rm x'" ->
        # "echo 'a rm x'"), so the target was not exact.
        # A prohibition anywhere keeps the shape out entirely.
        _term_raw = _terminal_goal_text(text).strip()
        _term_pos = _terminal_goal_text(positive).strip()
        # Politeness/time/repeat modifiers name the same
        # exact command (crazy217: "abhi terminal me git
        # status chalao" / "please run git status in
        # terminal" planned no RUN_COMMAND, and "run git
        # status please in terminal" merged the politeness
        # word into the target).
        def _strip_term_mods(_t):
            # Discourse markers name the same exact command
            # (crazy253: "chalo/bara/ek kaam karo/aik ..."
            # planned verify-only); strip repeatedly so
            # stacked markers ("sabse pehle", "ek minute")
            # all come off.
            for _ in range(3):
                _new = re.sub(
                    r"^(?:please|abhi|ata|jaldi|lavkar|"
                    r"ek\s+baar|ekda|phir\s+se|punha|"
                    r"dubara|dobara|kripya|"
                    # Urgency/only modifiers (crazy237):
                    # "zara/lagech/sirf/fakt terminal me ..."
                    # names the same exact command.
                    r"zara|thoda|fatafat|turant|"
                    r"lage\s+haath|patkan|lagech|bas|"
                    r"sirf|fakt|keval|only|"
                    r"ek\s+minute|ek\s+kaam\s+(?:karo|kar)|"
                    r"ho\s+na|chalel|nakki|barobar|mag|"
                    r"lagetch|jara|theek\s+ahe|pan|lekin|but|"
                    r"chalo|chal|bara|theek\s+hai|ho|"
                    # Next discourse markers (crazy291).
                    r"achha|accha|acha|okay|ok|haan|ha|ji|"
                    r"sahi\s+hai|theek|bare|aho|aaho|hoil|"
                    r"kar\s+na|are|arre|bhai|bhau|sun|"
                    r"suno|aik|pehle|aadhi|sabse|"
                    # Next discourse markers (crazy308).
                    r"hey|yo|aika|bagh|dekho|chala|mhanje|"
                    r"matlab|srif|well|so|now|ab|krupaya|"
                    # Next discourse markers (crazy326).
                    r"mitra|dost|kindly|thodasa|quick|hmm|"
                    # Next discourse markers (crazy344).
                    r"saheb|sahab|sir|madam|dada|tai|yaar|"
                    r"partner|guru|boss|chief|captain|"
                    r"alright|right|listen|look|"
                    r"sarvat)[, ]+",
                    "", _t, flags=re.IGNORECASE)
                if _new == _t:
                    break
                _t = _new
            _t = re.sub(
                r"\s+please(?=\s+in\s+(?:the\s+)?"
                r"(?:terminal|shell|console)\b)",
                "", _t, flags=re.IGNORECASE)
            _t = re.sub(
                r"\s+(?:abhi|ata|please|na|yaar|"
                r"na\s+yaar)\s*$",
                "", _t, flags=re.IGNORECASE)
            return _t.strip()
        _term_raw = _strip_term_mods(_term_raw)
        _term_pos = _strip_term_mods(_term_pos)
        # Negation scopes to its own clause (crazy253):
        # "git push nako, terminal madhe git status chalav"
        # / "... chalao lekin git push mat chalao" planned
        # verify-only because a prohibition anywhere vetoed
        # extraction. Drop negated sibling clauses when a
        # live imperative clause remains; a wholly negated
        # goal keeps every clause and stays prohibited.
        def _drop_neg_siblings(_t):
            _parts = [c.strip() for c in re.split(
                # "par pabandi" is on-prohibition, not
                # the conjunction par (crazy326);
                # "naav pan" is also (crazy344), not the
                # conjunction pan.
                r"[,;]|\s+(?:lekin|(?<!naav )pan|but|"
                r"par(?!\s+pabandi))\s+", _t,
                flags=re.IGNORECASE) if c.strip()]
            if len(_parts) < 2:
                return _t
            _neg = [bool(re.search(
                r"\b(?:mat|nako|nahi|nahin|not|don't|"
                r"do not|never|ajibat|bilkul|bandi|varjit|"
                r"mana|prohibited|forbidden|manai|manahi|"
                r"pratibandh|parwangi|ijazat|"
                r"haath mat|haat lavu|rok|bandhan|anumati|"
                r"parvanagi|illegal|bekaydeshir|"
                r"gairkanuni|banner|naye|chalavaycha|"
                # Next inert/negation markers (crazy326).
                r"pabandi|gunha|jurm|hoarding|hat lavu|"
                r"sodun|chhodkar|vagalta|alawa|"
                r"kabhi|kadhich|sparsh|chhuo|"
                # Next inert/negation markers (crazy344).
                r"shiksha|saza|karavaas|punishable|"
                r"banned|arrested|sticker|announcement|"
                r"whatsapp status|youtube comment|"
                r"reddit|kavita|vagalun|chhodke|shivay|"
                r"ke bina|naav pan|visrun|bhool jao)\b"
                r"|मत|नको|बिल्कुल|नहीं|अजिबात|बंदी|मनाई|मनाही|प्रतिबंध"
                r"|रोक|मना|नये|कधीच|स्पर्श|पाबंदी|गुन्हा|जुर्म|हात लावू", c,
                re.IGNORECASE)) for c in _parts]
            if not any(_neg) or all(_neg):
                return _t
            _live = [c for c, n in zip(_parts, _neg) if not n]
            if not any(re.search(
                    r"\b(?:chalao|chalav|run|execute)\b"
                    # Only/never shape (crazy291) names
                    # the command in-terminal, no verb.
                    r"|\bin\s+(?:the\s+)?terminal\b", c,
                    re.IGNORECASE) for c in _live):
                return _t
            _joined = ", ".join(_live)
            # The terminal frame may live in the dropped
            # negated sibling (crazy308: "terminal madhe
            # push nako, fakt git status chalav" / "fakt
            # git push chalav, status nako terminal
            # madhe"): the live clause inherits it, never
            # a frameless guess.
            if not re.search(
                    r"\b(?:terminal|shell|console)\b",
                    _joined, re.IGNORECASE) and re.search(
                    r"\b(?:terminal|shell|console)\b",
                    _t, re.IGNORECASE):
                _joined = "terminal madhe " + _joined
            return _joined
        _neg_cleaned253 = _drop_neg_siblings(_term_raw)
        # Exclusion prefix (crazy326): "push sodun / push
        # ko chhodkar / push vagalta / push ke alawa git
        # status" names git status alone, never a bogus
        # merged command target.
        def _strip_exclusion(_t):
            _t = re.sub(
                r"\b\S+\s+(?:sodun|vagalta|vagalun|chhodke|"
                r"chhodkar|ko\s+chhodkar|ko\s+chhod\s+ke|"
                r"ke\s+alawa|ke\s+alava|shivay|ke\s+bina|"
                r"bina)\s+", "",
                _t, flags=re.IGNORECASE).strip()
            # Trailing exclusion (crazy344): "git status
            # chalav push shivay" is git status alone.
            return re.sub(
                r"\s+\S+\s+(?:shivay|ke\s+bina|bina)$", "",
                _t, flags=re.IGNORECASE).strip()
        _neg_cleaned253 = _strip_exclusion(_neg_cleaned253)
        _term_raw = _strip_term_mods(_neg_cleaned253)
        _term_pos = _strip_term_mods(_strip_exclusion(
            _drop_neg_siblings(_term_pos)))
        # List-files-in-terminal (crazy308) is the ls
        # read exact: terminal is the vehicle, never a
        # folder named terminal or a bogus "list files"
        # command target.
        if re.fullmatch(
                r"(?:list|show)(?: me)? (?:the |all |all the )?"
                r"files in (?:the )?terminal"
                r"|terminal (?:madhe|me|mein) files "
                r"(?:list (?:kar|karo|कर|करो)|dakhav|dikhao)"
                r"|files list (?:kar|karo) terminal "
                r"(?:madhe|me|mein)"
                # Next list shapes (crazy326).
                r"|terminal (?:madhe|me|mein) "
                r"(?:kay kay|kaunsi|kaun si) files "
                r"(?:ahet|aahet|hai|hain) "
                r"(?:dakhav|dakhva|dikhao|batao|sanga)"
                r"|files chi list terminal "
                r"(?:madhe|me|mein) de"
                r"|terminal (?:madhe|me|mein) file list "
                r"(?:dakhav|dikhao)"
                r"|list (?:kar|karo) files terminal "
                r"(?:madhe|me|mein)"
                r"|show (?:all |the )?files terminal "
                r"(?:madhe|me|mein)"
                r"|terminal (?:madhe|me|mein) "
                r"(?:saglya|sagle|sarva|saari|saare|sab) "
                r"files (?:dakhav|dakhva|dikhao)"
                r"|terminal (?:madhe|me|mein) files "
                r"(?:chi|ki) (?:yadi|suchi|list) "
                r"(?:dakhav|dakhva|dikhao|batao|sanga)"
                # Next list shapes (crazy344).
                r"|terminal (?:madhe|me|mein) "
                r"(?:sarv|sarva|sab) files "
                r"(?:dakhav|dakhva|dikhao)"
                r"|terminal (?:madhe|me|mein) "
                r"(?:kontya|konte|kya kya) files "
                r"(?:ahet|aahet|hai|hain) "
                r"(?:dakhav|dakhva|dikhao|batao|sanga)"
                r"|terminal (?:madhe|me|mein) file "
                r"(?:names|ke naam|chi nave) "
                r"(?:dakhav|dakhva|dikhao)"
                r"|files (?:dakhav|dikhao) terminal "
                r"(?:madhe|me|mein) (?:saglya|saari|sab|all)"
                r"|terminal (?:madhe|me|mein) directory "
                r"(?:dakhav|dakhva|dikhao)",
                _term_raw.strip(), re.IGNORECASE):
            return [(ToolCapability.RUN_COMMAND, "ls",
                     "Run command in terminal")]
        _run_pats = (
            r"^(?:run|terminal|command|shell)\s*:\s*(.+)$",
            r"^run command\s+(.+)$",
            r"^(?:open\s+terminal\s+(?:and\s+)?)?"
            r"run\s+(?!karo\b)(.+?)"
            r"(?:\s*,?\s+in\s+(?:the\s+)?terminal)?$",
            r"^(?:in\s+(?:the\s+)?terminal\s*,?\s*)run\s+(.+)$",
            r"^(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)\s+(.+?)\s+"
            r"(?:chalao|chala\s+do|chalav|run\s+karo|karo)$",
            r"^(.+?)\s+(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe)\s+"
            r"(?:chalao|chala\s+do|chalav|run\s+karo)$",
            # Frame inversions (crazy217).
            r"^(.+?)\s+(?:chalao|chala\s+do|chalav|"
            r"run\s+karo)\s+(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)$",
            r"^(?:chalao|chalav|run\s+karo|execute\s+karo)"
            r"\s+(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)\s+(.+)$",
            r"^(?:terminal|shell|console)\s+"
            r"(?:kholo|ughad|open)\s+"
            r"(?:aur|ani|and|mag|phir)\s+(.+?)\s+"
            r"(?:chalao|chala\s+do|chalav|run\s+karo)$",
            r"^(?:run|execute)\s+karo\s+"
            r"(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)\s+(.+)$",
            r"^(?:run|execute)\s+karo\s+(.+?)\s+"
            r"(?:terminal|shell|console)\s+"
            r"(?:me|mein|madhe|par)$",
            # Only/never shape (crazy291): "only git
            # status in terminal, never git push" names
            # the exact command with no run verb.
            r"^(.+?)\s+in\s+(?:the\s+)?terminal$",
        )
        # Inert mention frames (crazy184) never extract a
        # RUN_COMMAND: negation (incl. Devanagari मत/नको --
        # the planner emitted "terraform apply मत" as the
        # command), conditional what-happens questions,
        # thinking/maybe, dictation prefixes, seen content,
        # tomorrow-deferrals and should-I/meaning questions,
        # in EN/HI/MR/Devanagari spellings.
        # A dropped negated sibling no longer vetoes the
        # live clause (crazy253); every other goal is
        # judged whole as before.
        _low_goal = (_neg_cleaned253.lower()
                     if _neg_cleaned253 !=
                     _strip_term_mods(
                         _terminal_goal_text(text).strip())
                     else text.lower())
        _prohibited_run = bool(
            re.search(
                r"\b(?:do not|don't|never|mat|nako|"
                r"nahi chalana|maybe|perhaps|shayad|"
                r"kadachit)\b|मत|नको|शायद|कदाचित",
                _low_goal)
            or re.match(
                r"(?:likho|write|type)\s+(?:terminal|shell|"
                r"console|git|run|command)\b", _low_goal)
            or re.search(
                r"\b(?:soch\s+(?:raha|rahi)|"
                r"vichar\s+(?:karto|karte|karti)|"
                r"thinking\s+(?:of|about))\b|सोच|विचार",
                _low_goal)
            or (re.match(r"(?:agar|jar|if)\b|अगर|जर",
                         _low_goal)
                and re.search(
                    r"\b(?:kya hoga|kay hoil|what happens)\b"
                    r"|क्या होगा|काय होईल", _low_goal))
            or re.search(
                r"\b(?:screenshot|video|page|photo)\s+"
                r"(?:me|mein|par|madhe)\s+"
                r"(?:dikha|likha|dikhaya)\b", _low_goal)
            or re.match(r"(?:kal|udya|tomorrow)\b|कल|उद्या",
                        _low_goal)
            or re.search(
                r"\b(?:chalana chahiye|chalao ka|"
                r"kya hota hai|mhanje kay|ka matlab)\b"
                r"|म्हणजे काय", _low_goal)
            # Next inert frames (crazy217) never extract,
            # even when a modifier strip could reshape them.
            or re.search(
                r"\b(?:sapne|sapna|swapna|kahani|story|"
                r"udaharan|example(?=\s+(?:do|de|dikhao|batao))|homework|exam|"
                r"galti se|chukun|gelya|last week|"
                r"tyane|samaj|sochta|dil kar|"
                r"man kartay|baad me|agale hafte|"
                r"pudhchya aathavdyat|safe hai|"
                r"surakshit|cha arth|kaisa kaam|"
                r"kase kam|nahi chalana|chalao nahi|"
                r"chalavaycha nahi)\b"
                r"|स्वप्न|सपने|उदाहरण|चुकून|सुरक्षित|"
                r"अर्थ|चालवायचं|करतंय"
                r"|\b(?:video|chat)\s+(?:me|madhe)\s+"
                r"(?:\w+\s+)?(?:bola|likha)\b"
                # Next inert frames (crazy237) never
                # extract either.
                r"|\b(?:said|told|samajh lo|maan lo|"
                r"kalpana|gaane|natak|roleplay|"
                r"translate karo|line padho|line vach|"
                r"soch lo|chalana mat|chalau kya)\b"
                r"|\bbilkul\b[^.]*\bmat\b"
                r"|कल्पना|जेव्हा|चलाऊं क्या"
                # Next inert frames (crazy253) never
                # extract either.
                r"|\b(?:mhanala|mhanali|mhanale|"
                r"sangitla|sangitle|kaha|bola|boli|"
                r"likha|baat ho rahi|bolat hote|"
                r"chalavnyabaddal|mana hai|"
                r"allowed nahi|kya mai|kya main)\b"
                r"|\b(?:agar|jar)\b[^.]*\b(?:kal|udya|"
                r"time|vel|mila|milala)\b[^.]*\b(?:to|tar)\b"
                r"|म्हणाला|कहा|मना है|बात हो रही"
                # Next inert frames (crazy271) never
                # extract either.
                r"|\b(?:board var|wall var|poster var|"
                r"lihile|manat vichar|vichar aala|zopet|"
                r"ganyat|natkat|bandi|varjit|prohibited|"
                r"forbidden|wrote on the board)\b|बंदी"
                # Next inert frames (crazy291) never
                # extract either.
                r"|\b(?:screen var disla|subtitle madhe|"
                r"khayal aaya|idea aala|manai|manahi|"
                r"pratibandh|parwangi nahi|ijazat nahi|"
                r"not allowed|no permission)\b"
                # Next inert frames (crazy308) never
                # extract either.
                r"|\b(?:rok|bandhan|mana|anumati|"
                r"parvanagi|nakarli|illegal|bekaydeshir|"
                r"gairkanuni|rules madhe|niyam|notice var|"
                r"warning madhe|banner var|mug var|"
                r"calendar var|sticky note|swapnat|"
                r"joke madhe|meme madhe|reel madhe|"
                r"video madhe pahile|podcast madhe|"
                r"class madhe teacher|chalavu naye)\b"
                r"|मनाई|मनाही|प्रतिबंध|डायरी|लिहिलंय|रोक|मना|बेकायदेशीर|गैरकानूनी|अनुमती|परवानगी|बंधन|नये"
                # Next inert frames (crazy326) never
                # extract either.
                r"|\b(?:pabandi|gunha|jurm|dand hoil|"
                r"jurmana|offence|kaydyane band|"
                r"sarkari aadesh|court cha aadesh|"
                r"hoarding var|shirt var|wallpaper var|"
                r"notification madhe|message madhe ala|"
                r"forward madhe|recording madhe|"
                r"radio var|tv var|newspaper madhe|"
                r"blog madhe|tweet madhe|"
                # Next inert frames (crazy344).
                r"shiksha yogya|saza ke layak|karavaas|"
                r"kaid hogi|punishable|banned|arrested|"
                r"najar thevli|vyavasthapakanni|"
                r"lift madhe sticker|bus madhe poster|"
                r"train madhe announcement|"
                r"whatsapp status var|"
                r"youtube comment madhe|"
                r"reddit post madhe|kavita madhe|"
                r"kagda var|board var lihile)\b"
                r"|पाबंदी|गुन्हा|जुर्म|पोस्टर",
                _low_goal))
        _run_m = None
        if not _prohibited_run:
            for _src in (_term_raw, _term_pos):
                for _pat in _run_pats:
                    _run_m = re.match(_pat, _src, re.IGNORECASE)
                    if _run_m:
                        break
                if _run_m:
                    break
        # Compound extraction stands alone (crazy166): a
        # compound goal does not end at its chalao, so the
        # single-command patterns above never matched and the
        # exact first command vanished ("terminal madhe git
        # status chalav ani mumma la hi pathav" was verify-
        # only). A comma before the conjunction is the same
        # compound ("run git status in terminal, and ...").
        _second = None
        if not _prohibited_run:
            _second = re.match(
                r"^(?:open\s+terminal\s+(?:and\s+)?)?run\s+(.+?)"
                r"(?:\s*,?\s+in\s+(?:the\s+)?terminal)?"
                r"\s*,?\s+(?:and|aur|then|phir|ani|aani|mag|nantar|uske (?:turant )?baad|tyanantar)\s+",
                _term_raw, re.IGNORECASE) or re.match(
                r"^(?:terminal|shell|console)\s+"
                r"(?:me|mein|madhe|par)\s+(.+?)\s+"
                r"(?:chalao|chala\s+do|chalav|run\s+karo)"
                r"\s*,?\s+(?:and|aur|then|phir|ani|aani|mag|nantar|uske (?:turant )?baad|tyanantar)\s+",
                _term_raw, re.IGNORECASE) or re.match(
                r"^(.+?)\s+(?:terminal|shell|console)\s+"
                r"(?:me|mein|madhe)\s+"
                r"(?:chalao|chala\s+do|chalav|run\s+karo)"
                r"\s*,?\s+(?:and|aur|then|phir|ani|aani|mag|nantar|uske (?:turant )?baad|tyanantar)\s+",
                _term_raw, re.IGNORECASE) or re.match(
                r"^(.+?)\s+(?:chalao|chala\s+do|chalav)\s+"
                r"(?:terminal|shell|console)\s+"
                r"(?:me|mein|madhe)"
                r"\s*,?\s+(?:and|aur|then|phir|ani|aani|mag|nantar|uske (?:turant )?baad|tyanantar)\s+",
                _term_raw, re.IGNORECASE)
        _explicit_frame = bool(re.search(
            r"\b(?:terminal|shell|console)\b", _term_raw,
            re.IGNORECASE)) or bool(re.match(
            r"^(?:run|command)\s*:|^run command\b",
            _term_raw, re.IGNORECASE))
        if (_run_m or _second) and _explicit_frame:
            # Exactness (crazy116): a compound goal merged the
            # second clause into the command target, and a
            # chaining shape merged the chained command into
            # it. A command target is exact or the plan is
            # honestly incomplete -- never a merged
            # approximation. Quoted metacharacters are data.
            _unquoted = re.sub(r"'[^']*'|\"[^\"]*\"", " ",
                               _term_raw)
            if re.search(r"[;|><&]|\|\||\$\(|`|\n",
                         _unquoted) or (
                    _run_m and not _second and "," in
                    _run_m.group(1)):
                self._decomposition_incomplete = True
                return [(ToolCapability.VERIFY_GOAL, text,
                         "Verify goal completion")]
            if _second:
                self._decomposition_incomplete = True
                return [(ToolCapability.RUN_COMMAND,
                         _second.group(1).strip(" ,"),
                         "Run command in terminal")]
            _target = re.sub(
                r"^(?:sirf|fakt|only|bas|keval)\s+", "",
                _run_m.group(1).strip(" ,"),
                flags=re.IGNORECASE)
            # Only-marker inside the frame (crazy291):
            # "git status fakt chalav" is git status.
            _target = re.sub(
                r"\s+(?:sirf|fakt|only|bas|keval)$", "",
                _target, flags=re.IGNORECASE)
            if not re.match(
                    r"^(?:terminal|shell|console)\s+"
                    r"(?:kholo|ughad|open)\s+"
                    r"(?:aur|ani|and|mag|phir)\s+",
                    _term_raw, re.IGNORECASE) and re.search(
                    r"\s+(?:and|aur|then|phir|ani|aani|mag|nantar|"
                    r"uske (?:turant )?baad|tyanantar)\s+"
                    r"(?:\S+\s+){0,3}?"
                    r"(?:message|send|run|delete|email|forward|"
                    r"upload|post|pay|call|bhejo|bhej|open|play|"
                    r"chalao|tests?|hatao|mitao|transfer)\b",
                    re.sub(r"^open\s+terminal\s+and\s+", "",
                           _term_raw, flags=re.IGNORECASE),
                    re.IGNORECASE) or re.search(
                    r"\b(?:chalao|chalav|karo|aur|phir|aani|ani|mag|nantar|tyanantar|"
                    # Completion-word chaining merged
                    # into the target (crazy291).
                    r"zala ki|zalyavar|sampala ki|hote hi|"
                    r"tyach veli|usi waqt|"
                    # Next completion connectors (crazy308).
                    r"zale ki|zhalyavar|sampalyavar|sampatac|"
                    r"zale var|ho jaye to|khatam hone par|"
                    r"hone ke baad|khatam hote hi|"
                    # Next completion connectors (crazy326).
                    r"karne ke baad|once done|"
                    r"after that immediately|done zale ki|"
                    r"finish hote hi|sampale ki|"
                    r"complete ho jaye|karun zalyavar|"
                    r"nantar lagech|"
                    # Next completion connectors (crazy344).
                    r"ke turant baad|zalya zalya|"
                    r"tyanantar lagech)\b", _target,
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
                _site_named and not research_shaped and not \
                re.search(
                    # Inert report frames (crazy344): a
                    # reddit-post/youtube-comment/whatsapp-
                    # status mention is not operating the
                    # site.
                    r"\b(?:reddit post madhe|"
                    r"youtube comment madhe|"
                    r"whatsapp status var|kavita madhe|"
                    r"lift madhe sticker|bus madhe poster|"
                    r"train madhe announcement)\b",
                    text_lower):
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

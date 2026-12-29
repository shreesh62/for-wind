"""LLM Decomposer — uses reasoning model to decompose goals into capabilities.

This is the brain of the General Operator. Instead of pattern-matching
goal types to pre-built step sequences, it THINKS about what the goal
requires and produces capability-based steps.

No task-specific pipelines. No ResearchPipeline, EmailPipeline, etc.
Just: Goal → LLM reasoning → Capability requirements → Tool selection.

The same decomposition handles ANY goal because the LLM reasons about
requirements, not templates.

Wiring truth (fix98 audit): this serves the legacy Level 2-3
Operator lane only (friday.operator.Operator via bridge/kernel
execution, through OperatorPlanner). The main panel lane is
friday.brain.planner.GoalPlanner + the human operator; nothing
there imports this module. It is live code on that legacy lane,
not dead code, and not the primary planner.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List

from friday.tools.registry import ToolCapability


# The available capabilities the LLM can choose from
_CAPABILITY_DESCRIPTIONS = """
Available capabilities (use ONLY these names):
- OPEN_APPLICATION: Launch or switch to an application
- SWITCH_WINDOW: Bring a window to foreground
- NAVIGATE_URL: Open a URL in browser
- READ_SCREEN: Read what's visible on screen
- READ_DOM: Read browser page content (text, links, elements)
- READ_UI_CONTROLS: Read desktop app controls
- READ_FILE: Read a file's contents
- SEARCH_WEB: Search the internet for information
- EXTRACT_WEB_CONTENT: Extract specific content from a web page
- GENERATE_TEXT: Generate text/content using AI
- SUMMARIZE: Summarize information
- CREATE_FILE: Create a new file
- EDIT_FILE: Modify an existing file
- MOVE_FILE: Move/rename a file
- SEND_MESSAGE: Send a message (any platform)
- SEND_EMAIL: Send an email
- CLICK_ELEMENT: Click something on screen
- TYPE_TEXT: Type text into a field
- SCROLL: Scroll to see more content
- RUN_COMMAND: Run a system command
- DOWNLOAD_FILE: Download a file from the web
- VERIFY_RESULT: Verify an intermediate result
- OPERATE_WEBSITE: Agentically operate a website (observe the page, decide what to click/type/scroll, act, repeat until the goal is done). Use this for ANY multi-step website interaction like logging in, posting, navigating menus, filling forms across pages, etc. The agent sees the live page and decides autonomously — you just provide the goal.
"""


@dataclass
class DecomposedStep:
    """A step produced by LLM decomposition."""

    capability: str  # ToolCapability value
    target: str
    description: str
    depends_on_previous: bool = True

    def __post_init__(self):
        from friday.planner._constraints import redacted_bounded
        for attr, cap in (("capability", 60), ("target", 2000),
                          ("description", 2000)):
            value = getattr(self, attr)
            # Redact before bounding: a directly-built step
            # must not carry a labelled secret into logs/plan
            # evidence (parsed steps already drop secrets).
            setattr(self, attr, redacted_bounded(value, cap)
                    if isinstance(value, str) else "")
        # Only exact False drops the dependency; corrupt values
        # keep the safe ordering instead of running ahead.
        self.depends_on_previous = self.depends_on_previous is not False


@dataclass
class DecompositionResult:
    """Result of LLM goal decomposition."""

    goal: str
    steps: List[DecomposedStep] = field(default_factory=list)
    reasoning: str = ""
    from_llm: bool = False
    incomplete: bool = False

    def __post_init__(self):
        from friday.planner._constraints import redacted_bounded
        self.goal = redacted_bounded(self.goal, 4000)
        _raw = self.steps if isinstance(
            self.steps, (list, tuple)) else None
        self.steps = [s for s in _raw
                      if isinstance(s, DecomposedStep)][:16] \
            if _raw is not None else []
        # Duplicate step objects would execute twice; the kept
        # set is not a clean plan.
        self.incomplete = self.incomplete is not False or _raw is None or (
            _raw is not None and len(self.steps) != len(_raw)) or \
            len({id(s) for s in self.steps}) != len(self.steps)
        self.reasoning = redacted_bounded(self.reasoning, 1000)
        self.from_llm = self.from_llm is True


class LLMDecomposer:
    """Uses a reasoning LLM to decompose arbitrary goals into capabilities.

    This is NOT pattern matching. The LLM actually thinks about:
    - What information is needed?
    - What actions produce the desired output?
    - What order makes sense?
    - What capabilities from the registry achieve each need?

    Usage:
        decomposer = LLMDecomposer(model_router=router)
        result = await decomposer.decompose(
            "Research gaming laptops under 80k and create a Word report"
        )
        # result.steps = [
        #   SEARCH_WEB "gaming laptops under 80000",
        #   READ_DOM "search results",
        #   NAVIGATE_URL "top result",
        #   EXTRACT_WEB_CONTENT "specs and prices",
        #   SEARCH_WEB "second laptop option",
        #   EXTRACT_WEB_CONTENT "comparison data",
        #   GENERATE_TEXT "comparison report content",
        #   CREATE_FILE "laptop_report.docx",
        #   VERIFY_RESULT "report created with content"
        # ]
    """

    SYSTEM_PROMPT = (
        "You are a task decomposition engine for an AI computer operator. "
        "Given a goal, output the MINIMAL sequence of capability steps to achieve it.\n\n"
        "RULES:\n"
        "- Each step uses exactly ONE capability from the list below.\n"
        "- NEVER duplicate work: if GENERATE_TEXT produces content, do NOT also TYPE_TEXT "
        "that content somewhere — CREATE_FILE already writes it.\n"
        "- NEVER add OPEN_APPLICATION or NAVIGATE_URL unless the goal EXPLICITLY names "
        "a website or app. For file-generation goals, GENERATE_TEXT + CREATE_FILE is "
        "sufficient.\n"
        "- SEARCH_WEB is only needed when the goal requires information the operator "
        "does not already have (e.g. 'research X', 'find out about Y').\n"
        "- Local files/folders/apps on this computer are NEVER a web search: "
        "use READ_FILE/RUN_COMMAND/READ_UI_CONTROLS on the local target. "
        "That includes researching HOW to do a local task (sorting, "
        "deduplicating, detecting blurry photos): the operator already "
        "knows local operations, so plan them directly, never SEARCH_WEB "
        "for a method and never create a script file the goal did not ask "
        "for. A RUN_COMMAND target describes the operation in plain words "
        "(e.g. 'list PDF files in the Downloads folder'), never shell "
        "syntax, flags, or an invented absolute path/username, unless the "
        "goal names that shell or path.\n"
        "- A report/summary/shortlist file needs its content produced first: "
        "GENERATE_TEXT (or SUMMARIZE) before CREATE_FILE, never CREATE_FILE alone "
        "for content nobody composed. Do not create a file the goal did not ask "
        "to save. End consequential multi-step plans with VERIFY_RESULT. "
        "VERIFY_RESULT only proves an outcome after the action "
        "that produces it, never before it; put a verify step "
        "between consecutive consequential steps. If you "
        "cannot decompose the whole goal, reply "
        "{\"decline\": true, \"reason\": \"...\"} with no steps "
        "instead of a partial plan or prose refusal.\n"
        "- Fewer steps is better. 2-6 steps is typical. More than 8 is almost always "
        "over-decomposed.\n\n"
        f"{_CAPABILITY_DESCRIPTIONS}\n\n"
        "Respond ONLY with a JSON array of steps. Each step: "
        '{"capability": "<NAME>", "target": "<what to act on>", "description": "<what this does>"}\n\n'
        "Example — 'Write a short note about Python and save it':\n"
        '[{"capability": "GENERATE_TEXT", "target": "a short note about Python", '
        '"description": "Compose the note"}, '
        '{"capability": "CREATE_FILE", "target": "python_note.txt", '
        '"description": "Save the note to a file"}]\n\n'
        "Example — 'Send Om a birthday message on WhatsApp':\n"
        '[{"capability": "NAVIGATE_URL", "target": "web.whatsapp.com", "description": "Open WhatsApp"}, '
        '{"capability": "OPERATE_WEBSITE", "target": "Find Om chat and send: Happy birthday Om!", '
        '"description": "Operate WhatsApp to send the message"}]\n\n'
        "Example — 'Open Instagram, log in if needed, and log out':\n"
        '[{"capability": "OPERATE_WEBSITE", '
        '"target": "Open instagram.com, log in if needed using the "'
        '"existing signed-in session, then find and click logout", '
        '"description": "Agentically operate Instagram for login and logout"}]\n\n'
        "NEVER put passwords, tokens or other secrets in a step target "
        "or description; refer to the existing signed-in session. "
        "Respect every prohibition in the goal ('do not email', 'do "
        "not pay') as a hard constraint.\n\n"
        "CRITICAL: For ANY goal that involves interacting with a website (clicking buttons, "
        "filling forms, navigating menus, logging in/out, posting, sending messages), use "
        "OPERATE_WEBSITE with the full sub-goal as the target. Do NOT decompose site "
        "interactions into separate CLICK_ELEMENT/TYPE_TEXT steps — the agent cannot know "
        "what to click without seeing the live page first. OPERATE_WEBSITE sees the page "
        "and decides autonomously."
    )

    def __init__(self, model_router=None) -> None:
        self._router = model_router

    async def decompose(self, goal: str, context: str = "") -> DecompositionResult:
        """Decompose a goal using LLM reasoning.

        Args:
            goal: The user's goal text
            context: Optional context (current state, previous results)

        Returns:
            DecompositionResult with capability-based steps
        """
        from friday.planner._constraints import bounded_goal
        goal = bounded_goal(goal, 4000)
        context = bounded_goal(context, 4000)
        self.last_llm_error = ""
        if not self._router:
            return self._fallback_decompose(goal)

        prompt = f"Goal: {goal}"
        if context:
            prompt += f"\nContext: {context}"

        try:
            from friday.models.router import ModelCapability
            response = await self._router.complete(
                prompt,
                capability=ModelCapability.REASONING,
                # Let the ModelRouter select by capability priority (primary:
                # lightning — clean JSON live-verified). No hardcoded model pin.
                max_tokens=600,
                temperature=0.2,
                system_prompt=self.SYSTEM_PROMPT,
            )

            # ok+error / truncated / unknown finish is not a
            # usable decomposition (missing finish is pinned ok).
            _finish = getattr(response, "finish_reason", None)
            from friday.planner._constraints import explicit_failure
            if explicit_failure(response) or (
                    isinstance(_finish, str) and _finish
                    and _finish not in ("stop", "end_turn",
                                        "stop_sequence")):
                raise RuntimeError("model response incomplete/error")
            steps = self._parse_response(
                response.text if isinstance(
                    getattr(response, "text", None), str) else "")
            if steps:
                truncated = getattr(self, "_parse_truncated", False)
                return DecompositionResult(
                    goal=goal,
                    steps=steps,
                    reasoning=f"LLM decomposed into {len(steps)} steps"
                    + (" (truncated; plan incomplete)"
                       if truncated else ""),
                    from_llm=True,
                    incomplete=truncated is True,
                )
        except Exception as exc:
            self.last_llm_error = type(exc).__name__

        result = self._fallback_decompose(goal)
        result.incomplete = True
        if getattr(self, "last_llm_error", ""):
            result.reasoning = (
                f"LLM decomposition failed "
                f"({self.last_llm_error}); " + result.reasoning)
        return result

    def decompose_sync(self, goal: str, context: str = "",
                       timeout_s: float = 45.0) -> DecompositionResult:
        """Synchronous wrapper for decompose, hard-bounded.

        Previously the no-loop path had no timeout at all and
        the running-loop path used ``with ThreadPoolExecutor``
        whose shutdown(wait=True) re-blocked past the 45s
        result timeout until the model call finished. Both
        paths now share the bounded worker; a timeout degrades
        to the honest fallback decomposition."""
        from friday.bounded_async import run_async_bounded
        try:
            return run_async_bounded(
                lambda: self.decompose(goal, context),
                timeout=timeout_s)
        except TimeoutError:
            self.last_llm_error = "TimeoutError"
            result = self._fallback_decompose(goal)
            # Same honesty as the async fallback: a timed-out
            # decomposition is not a complete plan.
            result.incomplete = True
            result.reasoning = (
                "LLM decomposition timed out; " + result.reasoning)
            return result

    # Capabilities that act on a named target; an empty target is
    # malformed output, not a step to improvise at execution time.
    _TARGET_REQUIRED = {
        "open_application", "navigate_url", "read_file", "search_web",
        "extract_web_content", "generate_text", "create_file",
        "edit_file", "move_file", "delete_file", "create_document",
        "send_message", "send_email", "click_element", "type_text",
        "run_command", "download_file", "upload_file",
        "operate_website",
    }
    _CONSEQUENTIAL = {
        "send_message", "send_email", "delete_file", "move_file",
        "run_command", "upload_file", "operate_website",
    }

    def _parse_response(self, text: str) -> List[DecomposedStep]:
        """Parse LLM JSON response into steps.

        Unknown capabilities are dropped, never reinterpreted as
        OPEN_APPLICATION (an invented tool must not become an app
        launch). Non-string fields, empty targets, secret-bearing
        steps and duplicate consequential steps are dropped too."""
        from friday.planner._constraints import (
            as_text, model_decline, outcome_claim,
            refusal_prose)
        from friday.secrets_text import contains_secret
        self._parse_truncated = False
        if not isinstance(text, str) or len(text) > 200_000:
            self._parse_truncated = True
            return []
        try:
            start = text.find("[")
            end = text.rfind("]") + 1
            if start < 0 or end <= start:
                return []
            # Decline shapes around the array (residuals-d):
            # a wrapper object saying decline/error/partial/
            # needs_clarification, or refusal prose beside the
            # array, disowns the steps inside it.  Extracting
            # the array anyway laundered a decline into a
            # clean decomposition.  A benign {"steps": [...]}
            # wrapper still rescues live output.
            if refusal_prose(text[:start] + " " + text[end:]):
                self._parse_truncated = True
                return []
            if text.lstrip().startswith("{"):
                try:
                    _wrapper = json.loads(
                        text[:start] + "[]" + text[end:])
                except ValueError:
                    _wrapper = None
                if isinstance(_wrapper, dict) and \
                        model_decline(_wrapper):
                    self._parse_truncated = True
                    return []
            def _no_dupes(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        raise ValueError(
                            "duplicate key in model output")
                    obj[k] = v
                return obj
            data = json.loads(text[start:end],
                              object_pairs_hook=_no_dupes)
            if not isinstance(data, list):
                return []
            steps = []
            seen = set()
            for item in data:
                if not isinstance(item, dict):
                    self._parse_truncated = True
                    continue
                # A declined/partial/error step, or a step
                # carrying its own approval/evidence claim,
                # refuses the whole decomposition: dropping
                # it and keeping the rest presents a partial
                # plan the model disowned as usable steps.
                from friday.human.executor_core import \
                    is_bypass_claim_name
                if model_decline(item) or any(
                        isinstance(k, str) and k.lower() not in (
                            "capability", "target",
                            "description", "depends_on_previous")
                        and is_bypass_claim_name(k)
                        for k in item):
                    self._parse_truncated = True
                    return []
                _t_raw = item.get("target", "")
                _d_raw = item.get("description", "")
                if (isinstance(_t_raw, str) and len(_t_raw) > 2000) or \
                        (isinstance(_d_raw, str)
                         and len(_d_raw) > 2000):
                    # A truncated target/description can name a
                    # different recipient/message: drop + flag.
                    self._parse_truncated = True
                    continue
                cap_raw = as_text(item.get("capability", ""), 60)
                target = as_text(_t_raw, 2000)
                description = as_text(_d_raw, 2000)
                if cap_raw is None or target is None \
                        or description is None:
                    self._parse_truncated = True
                    continue
                cap = cap_raw.strip().lower()
                try:
                    ToolCapability(cap)
                except ValueError:
                    # A dropped step means the kept subset is not
                    # the plan the model proposed.
                    self._parse_truncated = True
                    continue
                target = target.strip()
                if cap in self._TARGET_REQUIRED and not target:
                    self._parse_truncated = True
                    continue
                if contains_secret(target) or contains_secret(description):
                    self._parse_truncated = True
                    continue
                key = (cap, target.lower())
                exact_key = (cap, target.lower(),
                             description.strip().lower())
                if exact_key in seen:
                    # An exact duplicate step (any capability,
                    # e.g. create_file twice) is duplicate work.
                    self._parse_truncated = True
                    continue
                if key in seen and cap in self._CONSEQUENTIAL:
                    # Never double-send/delete/run, but a second
                    # distinct message to the same target was
                    # dropped: the kept plan is incomplete.
                    self._parse_truncated = True
                    continue
                seen.add(key)
                seen.add(exact_key)
                if len(steps) >= 16:
                    self._parse_truncated = True
                    break
                steps.append(DecomposedStep(
                    capability=cap, target=target,
                    description=description.strip()))
            # Evidence ordering (residuals-d): a verify step
            # only proves an outcome after the action that
            # produces it.  Verify-before-action with no
            # verify after the last producing step is stale
            # evidence, and a verify-only decomposition is a
            # decline shape, not a plan.  Reject whole for
            # replan/fallback rather than silently reorder a
            # consequential sequence.  A final consequential
            # step without its own verify stays usable: the
            # operator planner appends goal verification.
            # Consecutive consequential steps with no verify
            # between compound an unproven effect, so the
            # decomposition is incomplete, never clean.
            _verify = {"verify_result", "verify_goal"}
            _producing = self._CONSEQUENTIAL | {
                "create_file", "edit_file", "create_document",
                "download_file"}
            _read = {"read_screen", "read_dom",
                     "read_ui_controls", "read_file",
                     "extract_web_content"}
            if steps and all(s.capability in _verify
                             for s in steps):
                self._parse_truncated = True
                return []
            _last_producing = max(
                (i for i, s in enumerate(steps)
                 if s.capability in _producing), default=-1)
            _verify_after = any(
                s.capability in _verify
                for s in steps[_last_producing + 1:]) \
                if _last_producing >= 0 else False
            for _i, _step in enumerate(steps):
                if _step.capability in _verify | _read:
                    import re as _re
                    for _ref in _re.finditer(
                            r"\bstep\s*(\d{1,3})\b",
                            f"{_step.target} "
                            f"{_step.description}",
                            _re.IGNORECASE):
                        if int(_ref.group(1)) > _i + 1:
                            self._parse_truncated = True
                            return []
                if _last_producing > _i and not _verify_after \
                        and (_step.capability in _verify
                             or (_step.capability in _read
                                 and outcome_claim(
                                     f"{_step.target} "
                                     f"{_step.description}"))):
                    self._parse_truncated = True
                    return []
                if _step.capability in self._CONSEQUENTIAL:
                    _tail = steps[_i + 1:]
                    _next = next(
                        (s for s in _tail
                         if s.capability in _verify
                         or s.capability
                         in self._CONSEQUENTIAL), None)
                    if _next is not None and \
                            _next.capability \
                            in self._CONSEQUENTIAL:
                        self._parse_truncated = True
            return steps
        except (json.JSONDecodeError, ValueError):
            # Bracketed but unparseable (trailing junk,
            # duplicate keys): the plan is unknown, not
            # an honestly-empty decomposition.
            self._parse_truncated = True
            return []

    def _fallback_decompose(self, goal: str) -> DecompositionResult:
        """Fallback when LLM is unavailable — minimal generic decomposition.

        The fallback is only honest for information goals. Searching
        the verbatim goal for a send/delete/run goal (or one carrying
        a secret) would leak the goal to a search engine and still
        not do the task, so those get a verify-only plan that says
        decomposition was unavailable instead of pretending."""
        from friday.planner._constraints import (
            bounded_goal, categories_in, positive_text)
        from friday.planner.query_extractor import extract_search_query
        from friday.secrets_text import contains_secret
        goal = bounded_goal(goal, 4000)
        positive = positive_text(goal)
        cats = categories_in(positive)
        if contains_secret(goal) or cats & {
                "communicate", "delete", "payment", "run", "post",
                "call"}:
            return DecompositionResult(
                goal=goal,
                steps=[DecomposedStep(
                    capability="verify_result", target="goal",
                    description="Verify goal progress")],
                reasoning="Fallback decomposition (LLM unavailable); "
                          "goal needs model decomposition, not search",
                from_llm=False, incomplete=True)
        query = extract_search_query(positive) or "goal"
        return DecompositionResult(
            goal=goal,
            steps=[
                DecomposedStep(
                    capability="search_web", target=query,
                    description=f"Search for information about: {query}"),
                DecomposedStep(
                    capability="extract_web_content",
                    target="search results",
                    description="Read and extract relevant information"),
                DecomposedStep(
                    capability="verify_result", target="goal",
                    description="Verify goal progress"),
            ],
            reasoning="Fallback decomposition (LLM unavailable)",
            from_llm=False, incomplete=True,
        )

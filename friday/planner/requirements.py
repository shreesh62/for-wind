"""Requirements Discovery — the front door of the General Operator.

Per ADR-021: Before planning HOW to do something, FRIDAY must reason about
WHAT must be true for the goal to be complete. This is requirements thinking,
not workflow matching.

Goal: "Research France's position and email a position paper"
Requirements:
  - Information about France's position must be gathered
  - Sources must be official/credible
  - Facts must be extracted
  - Content must be synthesized into a paper
  - Document must be created and formatted
  - Document must be delivered via email
  - Delivery must be verified

Each requirement is then satisfied by composing capabilities. The same
requirements-discovery handles ANY goal because it reasons about completion
conditions, not task templates.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List


@dataclass
class Requirement:
    """A single condition that must be true for the goal to be complete."""

    description: str          # "Information about X must be gathered"
    satisfied: bool = False
    evidence: str = ""        # What proves this requirement is met
    blocking: bool = True     # Must this be done before the goal is complete?

    def __post_init__(self):
        if not isinstance(self.description, str):
            self.description = ""
        # Only a real True satisfies; "false"/1/None from model JSON
        # or a hand-built dict must never read as satisfied. An
        # unknown blocking value stays blocking (safe side).
        self.satisfied = self.satisfied is True
        self.blocking = self.blocking is not False
        if not isinstance(self.evidence, str):
            self.evidence = ""
        # Descriptions/evidence are logged and shown: redact
        # BEFORE truncating so a cut secret cannot leak its prefix.
        from friday.planner._constraints import redacted_bounded
        self.description = redacted_bounded(self.description, 500)
        self.evidence = redacted_bounded(self.evidence, 1000)


@dataclass
class RequirementSet:
    """The full set of requirements for a goal."""

    goal: str
    requirements: List[Requirement] = field(default_factory=list)
    reasoning: str = ""
    from_llm: bool = False
    # True when requirements were dropped/truncated: the set is
    # known-incomplete and can never read as all-satisfied.
    incomplete: bool = False

    def __post_init__(self):
        from friday.planner._constraints import redacted_bounded
        self.goal = redacted_bounded(self.goal, 4000)
        # A bare string is not a requirement list (per-character
        # requirements would fabricate a completion denominator).
        _raw = self.requirements if isinstance(
            self.requirements, (list, tuple)) else None
        self.requirements = [r for r in _raw
                             if isinstance(r, Requirement)][:50] \
            if _raw is not None else []
        # Only exact False is a known-complete set: a corrupt
        # incomplete value, a non-list requirement collection,
        # dropped entries, or the same requirement object twice
        # (duplicate evidence in the denominator) all mean the
        # denominator is unknown.
        self.incomplete = self.incomplete is not False or _raw is None or (
            _raw is not None and len(self.requirements) != len(_raw)) or \
            len({id(r) for r in self.requirements}) \
            != len(self.requirements)
        self.reasoning = redacted_bounded(self.reasoning, 1000)
        self.from_llm = self.from_llm is True

    @property
    def all_satisfied(self) -> bool:
        # No blocking requirements discovered is unknown, not done.
        if getattr(self, "incomplete", False) is not False:
            return False
        if not isinstance(self.requirements, (list, tuple)):
            return False
        # Mutated-in fakes are not requirements: only real
        # Requirement objects with a description can satisfy.
        if any(not isinstance(r, Requirement)
               or not isinstance(r.description, str)
               or not r.description.strip()
               for r in self.requirements):
            return False
        blocking = [r for r in self.requirements
                    if getattr(r, "blocking", True) is not False]
        return bool(blocking) and all(
            getattr(r, "satisfied", False) is True for r in blocking)

    @property
    def unsatisfied(self) -> List[Requirement]:
        if not isinstance(self.requirements, (list, tuple)):
            return []
        return [r for r in self.requirements
                if isinstance(r, Requirement)
                and getattr(r, "satisfied", False) is not True
                and getattr(r, "blocking", True) is not False]

    @property
    def completion_ratio(self) -> float:
        if not isinstance(self.requirements, (list, tuple)) or any(
                not isinstance(r, Requirement)
                for r in self.requirements):
            # Mutated-in fakes are not a completion denominator.
            return 0.0
        blocking = [r for r in self.requirements
                    if getattr(r, "blocking", True) is not False]
        if not blocking or getattr(self, "incomplete", False) is not False:
            return 0.0
        return sum(1 for r in blocking
                   if getattr(r, "satisfied", False) is True) \
            / len(blocking)


class RequirementsDiscovery:
    """Discovers what must be true for an arbitrary goal to be complete.

    This is NOT workflow matching. The LLM reasons about completion
    conditions for ANY goal. The output drives capability planning.

    Usage:
        discovery = RequirementsDiscovery(model_router=router)
        reqs = discovery.discover("Email a report about Q3 sales to my boss")
        # reqs.requirements = [
        #   "Q3 sales data must be gathered",
        #   "Data must be analyzed/summarized",
        #   "A report document must be created",
        #   "The report must be sent via email to the boss",
        #   "Email delivery must be confirmed"
        # ]
    """

    SYSTEM_PROMPT = (
        "You are the requirements-reasoning engine of an AI computer operator. "
        "Given a user's goal, determine WHAT MUST BE TRUE for the goal to be complete.\n\n"
        "RULES:\n"
        "- Requirements are COMPLETION CONDITIONS: observable facts that hold when done.\n"
        "- NEVER mention applications, tools, editors, IDEs, buttons, or UI steps.\n"
        "- NEVER include prerequisites the user already has (installed software, "
        "accounts, an open window). The operator handles HOW; you define WHAT.\n"
        "- Focus on: information gathered, content produced, files saved, actions "
        "verified.\n"
        "- 3-6 requirements is ideal. Fewer is better if fewer suffice.\n\n"
        "Think: 'When this goal is complete, the following are verifiably true...'\n\n"
        "Respond ONLY with a JSON array of requirement strings, ordered by dependency.\n\n"
        "Example goal: 'Write a short note about Python and save it'\n"
        'Response: ["A concise note about Python is composed", '
        '"The note is saved to a file on disk"]\n\n'
        "Example goal: 'Research the best laptop under 80k and create a comparison'\n"
        'Response: ["Information about laptops under 80k is gathered from sources", '
        '"At least 2-3 options are compared on key criteria", '
        '"A structured comparison report is synthesized", '
        '"The report is saved as a document file"]'
    )

    def __init__(self, model_router=None) -> None:
        self._router = model_router
        self.last_discover_error = ""

    def discover(self, goal: str, memory_context: str = "",
                 timeout_s: float = 60.0) -> RequirementSet:
        """Discover requirements for a goal (sync wrapper).

        Bounded on both paths via friday.bounded_async: the
        no-loop path previously had no timeout, and the
        running-loop path's timeout left the inner asyncio.run
        orphaned without cancelling its task. Timeout/failure
        degrades to the typed fallback, never a hang.
        """
        from friday.bounded_async import run_async_bounded
        try:
            result = run_async_bounded(
                lambda: self.discover_async(goal, memory_context),
                timeout=timeout_s, default_timeout=60.0)
            self.last_discover_error = ""
            return result
        except Exception as exc:  # noqa: BLE001 - fallback, typed
            from friday.exc_note import exc_note
            self.last_discover_error = (
                f"requirement discovery failed: {exc_note(exc)}")
            return self._fallback(goal)

    async def discover_async(
        self, goal: str, memory_context: str = ""
    ) -> RequirementSet:
        """Discover requirements using LLM reasoning.

        Recalled ``memory_context`` is supplied as context the model may use to
        interpret the goal (e.g. a known preference for a file format). It informs
        interpretation only — requirements are still derived from the goal.
        """
        from friday.planner._constraints import bounded_goal
        goal = bounded_goal(goal, 4000)
        memory_context = bounded_goal(memory_context, 4000)
        self.last_llm_error = ""
        if not self._router:
            return self._fallback(goal)

        try:
            from friday.models.router import ModelCapability
            user_prompt = f"Goal: {goal}"
            if memory_context and memory_context.strip():
                user_prompt = (
                    f"Known context about this user (may inform how the goal is "
                    f"interpreted; do NOT invent requirements from it):\n"
                    f"{memory_context.strip()[:1500]}\n\n{user_prompt}"
                )
            response = await self._router.complete(
                user_prompt,
                capability=ModelCapability.CLASSIFICATION,
                # Let the ModelRouter select by capability priority (primary:
                # qwen3.5-397b — fast ~1s, clean JSON). No hardcoded model pin.
                max_tokens=350,
                temperature=0.2,
                system_prompt=self.SYSTEM_PROMPT,
            )
            # ok+error / truncated / unknown finish is not a
            # usable requirement list (missing finish is pinned ok).
            _finish = getattr(response, "finish_reason", None)
            from friday.planner._constraints import explicit_failure
            if (explicit_failure(response)
                    or (isinstance(_finish, str) and _finish
                        and _finish not in ("stop", "end_turn",
                                            "stop_sequence"))):
                raise RuntimeError("model response incomplete/error")
            reqs = self._parse(response.text)
            if reqs:
                truncated = getattr(self, "_parse_truncated", False)
                reqs = self._augment_structural(goal, reqs)
                return RequirementSet(
                    goal=goal,
                    requirements=reqs,
                    reasoning=f"Discovered {len(reqs)} requirements"
                    + (" (truncated; set incomplete)"
                       if truncated else ""),
                    from_llm=True,
                    incomplete=truncated is True,
                )
        except Exception as exc:
            self.last_llm_error = type(exc).__name__

        result = self._fallback(goal)
        # The model was consulted and produced nothing usable
        # (malformed/oversized/empty): the weaker fallback set
        # must not read as a complete requirement denominator.
        result.incomplete = True
        if getattr(self, "last_llm_error", ""):
            # Fallback requirements may be weaker: say so in
            # the reasoning evidence law consumers read.
            result.reasoning = (
                f"LLM discovery failed "
                f"({self.last_llm_error}); fallback "
                f"requirements may be incomplete; "
                + result.reasoning)
        return result

    def _augment_structural(self, goal: str, reqs: List[Requirement]) -> List[Requirement]:
        """Guarantee goal-derived structural requirements the LLM may omit.

        If the goal explicitly asks to SAVE to a file or DELIVER/send, those are
        hard completion conditions. The LLM sometimes phrases requirements
        vaguely (all PRODUCE), which would let the operator falsely complete
        without a real file. We inject the missing structural requirement so the
        Evidence Law enforces it (a file requires a real file artifact; delivery
        requires confirmation).
        """
        from friday.verification.evidence_law import classify_requirement, RequirementKind

        from friday.planner._constraints import has_word, positive_text
        # Only the requested part of the goal creates structural
        # requirements: "do not save or email" must not inject the
        # very file/delivery requirements it prohibits, and
        # "profile"/"sender" are not file/send at a word boundary.
        g = positive_text(goal).lower()
        kinds = {classify_requirement(r.description) for r in reqs}

        wants_file = has_word(g, ["save", "file", "document",
                                  "spreadsheet", "report", "write"]) \
            or any(ext in g for ext in
                   [".txt", ".md", ".docx", ".csv", ".xlsx"])
        if wants_file and RequirementKind.FILE not in kinds:
            reqs.append(Requirement(
                description="The output must be saved to a file on disk",
                blocking=True,
            ))

        wants_deliver = has_word(g, ["email", "send", "deliver",
                                     "message", "dm"])
        if wants_deliver and RequirementKind.DELIVER not in kinds:
            reqs.append(Requirement(
                description="The output must be delivered to the recipient",
                blocking=True,
            ))

        # M17: guarantee a PRODUCE requirement for synthesis / gather+save goals.
        reqs = self._ensure_produce_requirement(goal, reqs)

        return reqs

    def _parse(self, text: str) -> List[Requirement]:
        """Parse the LLM JSON array of requirement strings.

        Bounded and deduped: a runaway model returning thousands of
        requirements (or one enormous string) cannot fan out into
        unbounded verification work, and duplicates do not inflate
        the completion denominator."""
        self._parse_truncated = False
        if not isinstance(text, str) or len(text) > 200_000:
            self._parse_truncated = True
            return []
        try:
            start = text.find("[")
            end = text.rfind("]") + 1
            if start < 0 or end <= start:
                return []
            # Decline wrapper/prose around the array disowns
            # the requirements inside it (residuals-d, same
            # shape as the planner/decomposer lanes).
            from friday.planner._constraints import (
                model_decline, refusal_prose)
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
            data = json.loads(text[start:end])
            if not isinstance(data, list):
                return []
            out: List[Requirement] = []
            seen = set()
            for item in data:
                if not isinstance(item, str):
                    # A dropped requirement shrinks the completion
                    # denominator: the kept subset is incomplete.
                    self._parse_truncated = True
                    continue
                _joined = " ".join(item.split())
                if len(_joined) > 500:
                    # Truncated requirement text is a different
                    # completion condition: set is incomplete.
                    self._parse_truncated = True
                desc = _joined[:500]
                if not desc:
                    self._parse_truncated = True
                    continue
                if desc.lower() in seen:
                    continue
                seen.add(desc.lower())
                if len(out) >= 12:
                    # More distinct requirements than the cap:
                    # the kept subset is incomplete, never a
                    # silently-smaller completion denominator.
                    self._parse_truncated = True
                    break
                out.append(Requirement(description=desc))
            return out
        except (json.JSONDecodeError, ValueError):
            return []

    def _fallback(self, goal: str) -> RequirementSet:
        """Minimal generic requirements when LLM unavailable.

        Even the fallback is requirement-shaped, not workflow-shaped.
        It reads only the requested (non-negated) part of the goal,
        at word boundaries, and never copies the goal verbatim into
        a requirement description (descriptions are logged and shown
        as evidence; a secret in the goal must not ride along)."""
        from friday.planner._constraints import (
            bounded_goal, has_word, positive_text)
        goal = bounded_goal(goal, 4000)
        g = positive_text(goal).lower()
        reqs = [Requirement(
            description="The requested goal must be addressed")]

        if has_word(g, ["research", "find", "search", "look up",
                        "gather"]):
            reqs.insert(0, Requirement(
                description="Relevant information must be gathered"))
        if has_word(g, ["write", "create", "generate", "report",
                        "summary", "produce", "summarize", "summarise",
                        "document", "paper", "cite", "citation",
                        "essay", "brief", "compose", "draft"]):
            reqs.append(Requirement(
                description="Content must be produced"))
        if has_word(g, ["save", "file", "document", "spreadsheet"]):
            reqs.append(Requirement(
                description="Output must be saved to a file"))
        if has_word(g, ["email", "send", "message", "deliver", "dm"]):
            reqs.append(Requirement(
                description="Output must be delivered to the recipient"))

        reqs = self._ensure_produce_requirement(goal, reqs)

        return RequirementSet(
            goal=goal,
            requirements=reqs,
            reasoning="Fallback requirements (LLM unavailable)",
            from_llm=False,
            # The generic fallback is a weaker denominator
            # than discovered requirements whether the model
            # failed or was never configured: it must never
            # read as a complete, all-satisfiable set.
            incomplete=True,
        )

    def _ensure_produce_requirement(self, goal: str, reqs: List[Requirement]) -> List[Requirement]:
        """M17: inject a PRODUCE requirement when a goal implies synthesis (a synthesis
        verb) or has a gather+save shape, and none exists yet."""
        from friday.verification.evidence_law import classify_requirement, RequirementKind
        from friday.planner._constraints import has_word, positive_text
        g = positive_text(goal).lower()
        if RequirementKind.PRODUCE in {classify_requirement(r.description) for r in reqs}:
            return reqs
        synthesis_verb = has_word(g, ["produce", "summarize", "summarise",
                                      "document", "paper", "cite",
                                      "citation", "essay", "brief"])
        implies_gather = has_word(g, ["research", "find", "search",
                                      "look up", "gather"])
        implies_save = has_word(g, ["save", "file", "document",
                                    "spreadsheet", "report"]) or \
            any(ext in g for ext in
                [".txt", ".md", ".docx", ".csv", ".xlsx"])
        if synthesis_verb or (implies_gather and implies_save):
            reqs.append(Requirement(description="A written summary must be synthesized and composed", blocking=True))
        return reqs

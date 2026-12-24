"""Goal Parser — converts natural language into structured Goal objects.

The parser extracts:
- Intent (what the user wants to achieve)
- Target (what app/resource/entity)
- Parameters (specifics like URLs, names, text)
- Constraints (timing, conditions)

Works at Level 2-3 complexity. Level 0-1 don't need planning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class GoalIntent(str, Enum):
    """High-level categories of user goals."""

    NAVIGATE = "navigate"       # Go to URL/page/app
    COMMUNICATE = "communicate" # Send message/email
    SEARCH = "search"           # Find information
    CREATE = "create"           # Create file/document/content
    AUTOMATE = "automate"       # Automated workflow
    MANAGE = "manage"           # Organize/move/delete files
    CONTROL = "control"         # Control media/system
    RESEARCH = "research"       # Multi-source research
    UNKNOWN = "unknown"


@dataclass
class GoalParameter:
    """A parameter extracted from the goal."""

    name: str
    value: str
    confidence: float = 1.0

    def __post_init__(self):
        import math
        self.name = self.name[:100] if isinstance(self.name, str) else ""
        self.value = self.value[:2000] \
            if isinstance(self.value, str) else ""
        conf = self.confidence
        try:
            ok = not isinstance(conf, bool) and isinstance(
                conf, (int, float)) and math.isfinite(float(conf))
        except OverflowError:
            ok = False
        self.confidence = max(0.0, min(1.0, float(conf))) if ok else 0.0

    def __repr__(self) -> str:
        # Parameter values can carry message text or secrets;
        # reprs reach logs, so redact before bounding.
        from friday.planner._constraints import redacted_bounded
        return (f"GoalParameter(name={self.name!r}, "
                f"value={redacted_bounded(self.value, 120)!r}, "
                f"confidence={self.confidence!r})")


@dataclass
class Goal:
    """Structured representation of a user's goal.

    A goal is what the user wants to achieve, broken down into
    intent, target, parameters, and sub-goals (for multi-step).
    """

    raw_text: str
    intent: GoalIntent
    target: str = ""
    parameters: List[GoalParameter] = field(default_factory=list)
    sub_goals: List["Goal"] = field(default_factory=list)
    constraints: Dict[str, str] = field(default_factory=dict)
    confidence: float = 0.0

    @property
    def is_multi_step(self) -> bool:
        """Whether this goal has sub-goals."""
        return isinstance(self.sub_goals, list) \
            and len(self.sub_goals) > 0

    def __post_init__(self):
        # Type abuse from callers/model JSON must not poison the
        # plan: confidence is a finite 0..1 float, collections are
        # real lists/dicts, text fields are strings.
        import math
        self.raw_text = self.raw_text[:4000] \
            if isinstance(self.raw_text, str) else ""
        self.target = self.target[:2000] \
            if isinstance(self.target, str) else ""
        if isinstance(self.intent, str) and not isinstance(
                self.intent, GoalIntent):
            try:
                self.intent = GoalIntent(self.intent)
            except ValueError:
                self.intent = GoalIntent.UNKNOWN
        elif not isinstance(self.intent, GoalIntent):
            self.intent = GoalIntent.UNKNOWN
        self.parameters = [p for p in self.parameters
                           if isinstance(p, GoalParameter)][:50] \
            if isinstance(self.parameters, (list, tuple)) else []
        self.sub_goals = [g for g in self.sub_goals
                          if isinstance(g, Goal)][:50] \
            if isinstance(self.sub_goals, (list, tuple)) else []
        _constraints = {}
        if isinstance(self.constraints, dict):
            for k, v in list(self.constraints.items())[:50]:
                # Keys colliding after truncation are ambiguous:
                # first wins, never a silent overwrite.
                _key = str(k)[:100]
                if _key not in _constraints:
                    _constraints[_key] = v[:500] \
                        if isinstance(v, str) else ""
        self.constraints = _constraints
        conf = self.confidence
        try:
            _finite = math.isfinite(float(conf)) if isinstance(
                conf, (int, float)) else False
        except OverflowError:
            _finite = False  # huge int must not crash the sanitiser
        if isinstance(conf, bool) or not isinstance(conf, (int, float)) \
                or not _finite:
            conf = 0.0
        self.confidence = max(0.0, min(1.0, float(conf)))

    def __repr__(self) -> str:
        # Raw goal/target text can carry secrets; reprs reach
        # logs, so redact before bounding (fields stay intact
        # for execution).
        from friday.planner._constraints import redacted_bounded
        return (f"Goal(raw_text={redacted_bounded(self.raw_text, 120)!r}, "
                f"intent={self.intent!r}, "
                f"target={redacted_bounded(self.target, 120)!r}, "
                f"parameters=<{len(self.parameters) if isinstance(self.parameters, (list, tuple)) else 0} withheld>, "
                f"sub_goals=<{len(self.sub_goals) if isinstance(self.sub_goals, (list, tuple)) else 0}>, "
                f"confidence={self.confidence!r})")

    @property
    def step_count(self) -> int:
        """Total number of steps (including sub-goals).

        Iterative with a visited set: a cyclic or absurdly deep
        sub-goal graph (hand-built or model-built) must not blow
        the stack or loop forever."""
        count = 0
        seen = set()
        stack = [self]
        while stack and count < 1000:
            goal = stack.pop()
            if id(goal) in seen:
                continue
            seen.add(id(goal))
            subs = goal.sub_goals if isinstance(
                getattr(goal, "sub_goals", None), list) else []
            subs = [g for g in subs if isinstance(g, Goal)][:50]
            if not subs:
                count += 1
            else:
                stack.extend(subs)
        return max(1, count)

    def get_param(self, name: str) -> Optional[str]:
        """Get a parameter value by name.

        Duplicate parameters with differing values are ambiguous
        identity: first-match must not pick e.g. a recipient.
        """
        params = self.parameters if isinstance(
            self.parameters, list) else []
        values = [p.value for p in params[:50]
                  if isinstance(p, GoalParameter) and p.name == name
                  and isinstance(p.value, str)]
        if not values or len(set(values)) != 1:
            return None
        return values[0]


# --- Pattern matching for goal extraction ---

_NAVIGATE_PATTERNS = [
    (r"(?:go to|open|navigate to|visit)\s+(.+)", "navigate"),
    (r"(?:launch|start|run)\s+(.+)", "launch"),
]

_COMMUNICATE_PATTERNS = [
    (r"(?:send|message|text|dm)\s+(.+?)(?:\s+(?:saying|that|with message)\s+(.+))?$", "send"),
    (r"(?:email|mail)\s+(.+?)(?:\s+(?:about|saying|with subject)\s+(.+))?$", "email"),
    (r"(?:call|ring)\s+(.+)", "call"),
]

_SEARCH_PATTERNS = [
    (r"(?:search|look up|find|google)\s+(?:for\s+)?(.+)", "search"),
]

_CREATE_PATTERNS = [
    (r"(?:create|make|build|generate)\s+(.+)", "create"),
    (r"(?:write|draft|compose)\s+(.+)", "write"),
]

_APP_KEYWORDS = {
    "chrome", "whatsapp", "instagram", "gmail", "spotify",
    "notepad", "vscode", "terminal", "explorer", "youtube",
    "amazon", "twitter", "discord", "telegram", "excel",
}


class GoalParser:
    """Parses natural language commands into structured Goal objects.

    Handles:
    - Single-step goals ("Open Chrome")
    - Multi-step goals ("Open WhatsApp and send Om hello")
    - Complex goals with parameters ("Search Amazon for laptops under 50k")

    Usage:
        parser = GoalParser()
        goal = parser.parse("Open WhatsApp and send Om hello")
        print(goal.intent)       # GoalIntent.COMMUNICATE
        print(goal.is_multi_step) # True
        print(goal.sub_goals[0].intent) # GoalIntent.NAVIGATE
    """

    def parse(self, text: str) -> Goal:
        """Parse a natural language command into a Goal.

        Args:
            text: User's command text

        Returns:
            Structured Goal object
        """
        if not isinstance(text, str):
            return Goal(raw_text="", intent=GoalIntent.UNKNOWN)
        if len(text.strip()) > 4000:
            # Parsing only the prefix at full confidence drops
            # whatever the tail asked for (or prohibited).
            return Goal(raw_text=text.strip()[:4000],
                        intent=GoalIntent.UNKNOWN,
                        target=text.strip()[:4000], confidence=0.2,
                        constraints={"too_long": str(len(text.strip()))})
        text = text.strip()
        if not text:
            return Goal(raw_text=text, intent=GoalIntent.UNKNOWN)

        # Check for multi-step (connected by "and", "then", "after that")
        steps = self._split_steps(text)

        if len(steps) > 20:
            # An unbounded clause fan-out is not a plan; refuse to
            # silently truncate it into a partial plan.
            return Goal(raw_text=text, intent=GoalIntent.UNKNOWN,
                        target=text, confidence=0.2,
                        constraints={"too_many_steps": str(len(steps))})
        if len(steps) > 1:
            sub_goals = [self._parse_single(step) for step in steps]
            # Overall intent is the last meaningful step
            primary_intent = sub_goals[-1].intent if sub_goals else GoalIntent.UNKNOWN

            return Goal(
                raw_text=text,
                intent=primary_intent,
                sub_goals=sub_goals,
                confidence=min(g.confidence for g in sub_goals) * 0.9,
            )

        return self._parse_single(text)

    def _parse_single(self, text: str) -> Goal:
        """Parse a single-step command.

        The instruction verb must lead the clause (after an optional
        "please"): "write about how to send messages" is writing,
        not sending, and "research how to open chrome" is research,
        not navigation. A leading negation is a prohibition, never
        the command it negates.
        """
        text_lower = text.lower().strip().replace(
            "\u2019", "'").replace("\u2018", "'")
        body = re.sub(r"^(?:please|kindly)[, ]+", "", text_lower)

        if re.match(
                r"(?:do[-\s]+not|don'?t|dont|cannot|can'?t|couldn'?t|"
                r"shouldn'?t|mustn'?t|never(?:[-\s]+ever)?|without|"
                r"avoid|refrain(?:\s+from)?|no\s+\w+ing|mat)\b",
                body):
            return Goal(raw_text=text, intent=GoalIntent.UNKNOWN,
                        target=text, confidence=0.3,
                        constraints={"prohibition": text})

        # Research/complex first: it describes the whole clause.
        if re.match(r"(?:research|compare|analyze|analyse|"
                    r"summarize all|summarise all)\b", body):
            return Goal(raw_text=text, intent=GoalIntent.RESEARCH,
                        target=text, confidence=0.7)

        for pattern, _ in _NAVIGATE_PATTERNS:
            match = re.match(pattern, body)
            if match:
                return Goal(raw_text=text, intent=GoalIntent.NAVIGATE,
                            target=match.group(1).strip(),
                            confidence=0.85)

        # "send <message> to <recipient>" before the generic send.
        m = re.match(r"send\s+(.+?)\s+to\s+(.+)$", body)
        if m and m.group(1).strip() not in (
                "a message", "message", "an email", "email", "a text",
                "text", "a dm", "dm"):
            recipient = m.group(2).strip()
            return Goal(
                raw_text=text, intent=GoalIntent.COMMUNICATE,
                target=recipient,
                parameters=[GoalParameter(name="recipient",
                                          value=recipient),
                            GoalParameter(name="message",
                                          value=m.group(1).strip())],
                confidence=0.8)

        for pattern, action in _COMMUNICATE_PATTERNS:
            match = re.match(pattern, body)
            if match:
                recipient = match.group(1).strip()
                message = match.group(2).strip() \
                    if match.lastindex and match.lastindex >= 2 \
                    and match.group(2) else ""
                params = [GoalParameter(name="recipient",
                                        value=recipient)]
                if message:
                    params.append(GoalParameter(name="message",
                                                value=message))
                return Goal(raw_text=text,
                            intent=GoalIntent.COMMUNICATE,
                            target=recipient, parameters=params,
                            confidence=0.8)

        for pattern, _ in _SEARCH_PATTERNS:
            match = re.match(pattern, body)
            if match:
                query = match.group(1).strip()
                return Goal(raw_text=text, intent=GoalIntent.SEARCH,
                            target=query,
                            parameters=[GoalParameter(name="query",
                                                      value=query)],
                            confidence=0.8)

        for pattern, _ in _CREATE_PATTERNS:
            match = re.match(pattern, body)
            if match:
                return Goal(raw_text=text, intent=GoalIntent.CREATE,
                            target=match.group(1).strip(),
                            confidence=0.75)

        if re.match(r"(?:play|pause|stop|resume|mute|unmute|"
                    r"volume\b.*|set\s+(?:the\s+)?volume)\b", body):
            return Goal(raw_text=text, intent=GoalIntent.CONTROL,
                        target=text, confidence=0.75)

        return Goal(raw_text=text, intent=GoalIntent.UNKNOWN,
                    target=text, confidence=0.4)

    def _split_steps(self, text: str) -> List[str]:
        """Split multi-step commands into individual steps."""
        # Split on connectors
        connectors = [
            r"\s+and then\s+",
            r"\s+then\s+",
            r"\s+after that\s+",
            r"\s+followed by\s+",
            r"\s+and\s+(?=(?:open|send|click|type|search|navigate|download|create|message|email|research|compare|analyze|write|do[-\s]+not|don'?t|never|refrain|avoid))",
        ]

        parts = [text]
        for connector in connectors:
            new_parts = []
            for part in parts:
                split = re.split(connector, part, flags=re.IGNORECASE)
                new_parts.extend(s.strip() for s in split if s.strip())
            parts = new_parts

        return parts

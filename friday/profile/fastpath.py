"""Fast path: common commands skip heavy planning entirely.

"Open Gmail" does not need a multi-agent plan. Deterministic intent
matching routes everyday commands straight to a routine in
microseconds; anything unmatched falls through to the full operator
brain. Speed where it is free, intelligence where it is needed --
multiple paths internally, one coherent JARVIS on the surface.

Routines are GUI routines (open the site in the real browser, like a
human), not service connectors. Handlers are injected by the runtime;
with no handler the router still reports the matched routine so the
executor can run its learned GUI trajectory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Pattern


@dataclass(frozen=True)
class FastResult:
    handled: bool
    routine: str = ""
    args: Dict[str, Any] = field(default_factory=dict)
    output: Any = None


@dataclass
class _Rule:
    pattern: Pattern[str]
    routine: str
    handler: Optional[Callable[[Dict[str, Any]], Any]] = None


# Everyday commands -> GUI routine names. URLs are where a human would
# go in the browser; there is no Gmail/Maps API anywhere in this path.
_BUILTIN: List[tuple] = [
    (r"^(?:open|check|show)(?: my)? (?:e-?mail|gmail|inbox)$", "open_gmail"),
    (r"^(?:open|show)(?: google)? maps?(?: for (?P<query>.+))?$", "open_maps"),
    (r"^(?:open|play)(?: on)? youtube(?: (?P<query>.+))?$", "open_youtube"),
    (r"^(?:open|launch) (?P<app>[a-z0-9 ._-]+)$", "open_app"),
    (r"^(?:search|google)(?: for)? (?P<query>.+)$", "web_search"),
    (r"^what(?:'s| is) the time$", "tell_time"),
    (r"^what(?:'s| is) (?:the )?date(?: today)?$", "tell_date"),
    (r"^(?:take a )?screenshot$", "screenshot"),
    (r"^(?:lock)(?: the)? (?:laptop|computer|screen)$", "lock_screen"),
]


class FastPathRouter:
    def __init__(self, *, with_builtins: bool = True) -> None:
        self._rules: List[_Rule] = []
        if with_builtins:
            for pattern, routine in _BUILTIN:
                self.add(pattern, routine)

    def add(self, pattern: str, routine: str,
            handler: Optional[Callable[[Dict[str, Any]], Any]] = None) -> None:
        self._rules.append(_Rule(re.compile(pattern, re.IGNORECASE),
                                 routine, handler))

    def route(self, command: str) -> FastResult:
        """Match a command. Unmatched -> handled=False, operator's turn."""
        text = " ".join(command.strip().lower().split()).rstrip(".!?")
        # Strip a leading wake/name address: "jarvis, open gmail".
        text = re.sub(r"^(?:hey )?[a-z]+[, ]+(?=(?:open|check|show|play|"
                      r"search|google|what|take|lock)\b)", "", text, count=1) \
            if "," in command else text
        for rule in self._rules:
            m = rule.pattern.match(text)
            if m:
                args = {k: v for k, v in m.groupdict().items() if v}
                output = rule.handler(args) if rule.handler else None
                return FastResult(True, rule.routine, args, output)
        return FastResult(False)

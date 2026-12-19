"""Latency route planner (slice 8): smart + fast, no cursor theatre.

The route rule: switch human/computer mode anywhere mid-task;
scroll/open tabs direct; same output, faster computer route always
wins; human GUI only where necessary (service tasks, CAPTCHA/2FA/
payment/UAC, sites requiring human touch).

Routes measured/estimated per task: keyboard shortcut, terminal/
PowerShell allowlist, direct launch/protocol, Windows API/COM/UIA,
DOM/CDP, GUI clicks. The planner picks the fastest VERIFIED route
(evidence read-back required), falls back when verification fails,
and learns route latency per app/site in procedural memory.
Service tasks stay human GUI (Gmail in Chrome, never a connector);
machine tasks take the fastest official route. Background routes
never move the cursor.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

ROUTES = ("shortcut", "terminal", "direct_launch", "windows_api",
          "com_uia", "dom_cdp", "gui_clicks", "human_lane")
# Prior latency estimates (ms) before learning kicks in.
PRIOR_MS = {"shortcut": 80.0, "terminal": 250.0,
            "direct_launch": 400.0, "windows_api": 60.0,
            "com_uia": 180.0, "dom_cdp": 220.0,
            "gui_clicks": 2500.0, "human_lane": 30000.0}
BACKGROUND_ROUTES = ("terminal", "direct_launch", "windows_api",
                     "com_uia", "dom_cdp")
CURSOR_ROUTES = ("gui_clicks",)     # moves cursor: foreground only
HUMAN_ONLY_REASONS = ("captcha", "two_factor", "payment", "uac",
                      "locked", "human_touch_site")

# Terminal/PowerShell allowlist: read/query + safe machine verbs.
# Anything else (delete, format, credential access, network exfil)
# is refused here and must go through approval-gated routes.
# Read/query verbs only. Process launch, clipboard writes and any
# credential verb are NOT terminal-allowlisted: they go through the
# approval-gated GUI/API routes. Get-Credential is explicitly out.
TERMINAL_ALLOWLIST = (
    r"^Get-(Date|ChildItem|Item|Content|Process|Service|ComputerInfo|"
    r"Location|Host|Uptime|Volume|Disk|NetAdapter|IPAddress)(\s|$)",
    r"^Test-Path\s", r"^winget\s+(list|show|search)(\s|$)",
    r"^git\s+(status|log|diff|branch)(\s|$)",
    r"^ipconfig(\s+/all)?$", r"^ping\s+[A-Za-z0-9._-]+$",
    r"^where\.exe\s+[A-Za-z0-9._-]+$", r"^tasklist(\s|$)",
)
_TERMINAL_DENY = re.compile(
    r"(?i)\b(remove-item|del|erase|format|shutdown|restart-computer|"
    r"invoke-expression|iex|downloadstring|net\s+user|reg\s+delete|"
    r"cipher|vssadmin|bcdedit|get-credential|start-process|"
    r"set-clipboard|invoke-command|invoke-webrequest|"
    r"invoke-restmethod|curl|wget|powershell|cmd)\b")
# Shell chaining / substitution / redirection anywhere = refused.
_TERMINAL_META = re.compile(r"[;|&<>`$\n\r]|\$\(|\|\||&&")


def terminal_allowed(command: str) -> dict:
    cmd = (command or "").strip()
    if not cmd or _TERMINAL_META.search(cmd):
        return {"allowed": False,
                "reason": "empty or chained/substituted terminal "
                          "command refused; one allowlisted verb only"}
    if _TERMINAL_DENY.search(cmd):
        return {"allowed": False,
                "reason": "destructive/credential terminal verb "
                          "refused; use approval-gated route"}
    if any(re.search(p, cmd, re.IGNORECASE)
           for p in TERMINAL_ALLOWLIST):
        return {"allowed": True, "reason": "allowlisted terminal verb"}
    return {"allowed": False,
            "reason": "not on terminal allowlist; GUI/API route "
                      "or explicit approval required"}


@dataclass
class RouteCandidate:
    route: str
    app: str = ""
    detail: str = ""
    available: bool = True
    verified_history: float = 0.9    # 0..1 past verification rate
    moves_cursor: bool = False
    human_touch: bool = False        # site/task needs human GUI

    @property
    def background_safe(self) -> bool:
        return self.route in BACKGROUND_ROUTES and not self.moves_cursor


@dataclass
class RoutePlan:
    task: str
    task_class: str                  # service | machine
    chosen: str
    estimates_ms: Dict[str, float]
    reason: str
    evidence_required: str
    mode: str                        # computer | human
    fallbacks: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return vars(self).copy()


class RouteLatencyLearner:
    """EWMA latency + verification rate per (app, route).

    Persisted into procedural memory when a MemoryBrain is given:
    learned routes are how JARVIS gets faster on this laptop.
    """

    def __init__(self, brain=None) -> None:
        self._stats: Dict[tuple, dict] = {}
        self._lock = threading.Lock()
        self.brain = brain

    def estimate(self, app: str, route: str) -> float:
        with self._lock:
            stat = self._stats.get((app, route))
        if stat and stat["samples"]:
            return stat["ewma_ms"]
        return PRIOR_MS.get(route, 1000.0)

    def verification_rate(self, app: str, route: str) -> float:
        with self._lock:
            stat = self._stats.get((app, route))
        if stat and stat["samples"]:
            return stat["verified"] / stat["samples"]
        return 0.9

    def record(self, app: str, route: str, elapsed_ms: float,
               verified: bool) -> None:
        with self._lock:
            stat = self._stats.setdefault(
                (app, route), {"ewma_ms": PRIOR_MS.get(route, 1000.0),
                               "samples": 0, "verified": 0})
            alpha = 0.35
            stat["ewma_ms"] = (1 - alpha) * stat["ewma_ms"] \
                + alpha * max(1.0, elapsed_ms)
            stat["samples"] += 1
            stat["verified"] += 1 if verified else 0
            snapshot = dict(stat)
        if self.brain is not None:
            try:
                self.brain.remember(
                    f"route {route} for {app or 'general'} takes "
                    f"~{snapshot['ewma_ms']:.0f}ms, verified "
                    f"{snapshot['verified']}/{snapshot['samples']}",
                    tier="procedural", domain="knowledge",
                    subject=app or "general",
                    predicate=f"route latency {route}",
                    source="inferred",
                    provenance="route planner learning",
                    confidence=0.8)
            except Exception:
                pass

    def stats_view(self) -> dict:
        with self._lock:
            return {f"{app}|{route}": dict(stat)
                    for (app, route), stat in self._stats.items()}


class RoutePlanner:
    def __init__(self, learner: Optional[RouteLatencyLearner] = None,
                 brain=None) -> None:
        self.learner = learner or RouteLatencyLearner(brain=brain)

    def candidates_for(self, task: str, task_class: str, *,
                       app: str = "",
                       human_reason: str = "") -> List[RouteCandidate]:
        if human_reason in HUMAN_ONLY_REASONS:
            return [RouteCandidate("human_lane", app,
                                   f"human required: {human_reason}",
                                   human_touch=True)]
        if task_class == "service":
            # Human GUI surface (Gmail in Chrome); inside it, direct
            # DOM/CDP + shortcuts beat cursor clicks. No connector,
            # no terminal shortcut around the service.
            return [
                RouteCandidate("dom_cdp", app,
                               "DOM/accessibility + direct tab/scroll"),
                RouteCandidate("shortcut", app,
                               "site keyboard shortcuts"),
                RouteCandidate("gui_clicks", app,
                               "visible GUI clicks",
                               moves_cursor=True, human_touch=True),
            ]
        return [
            RouteCandidate("windows_api", app, "official Win32/WinRT"),
            RouteCandidate("shortcut", app, "keyboard shortcut"),
            RouteCandidate("terminal", app,
                           "allowlisted terminal/PowerShell"),
            RouteCandidate("direct_launch", app,
                           "ShellExecute/protocol URI/direct tab"),
            RouteCandidate("com_uia", app, "COM/UIA patterns"),
            RouteCandidate("dom_cdp", app, "DOM/CDP direct"),
            RouteCandidate("gui_clicks", app, "GUI clicks last resort",
                           moves_cursor=True),
        ]

    def plan(self, task: str, *, task_class: str = "machine",
             app: str = "", human_reason: str = "",
             background: bool = False,
             candidates: Optional[List[RouteCandidate]] = None
             ) -> RoutePlan:
        candidates = candidates or self.candidates_for(
            task, task_class, app=app, human_reason=human_reason)
        usable = []
        estimates: Dict[str, float] = {}
        for cand in candidates:
            if not cand.available:
                continue
            if background and not cand.background_safe:
                continue  # no cursor movement in background, ever
            if cand.route == "terminal" and cand.detail.startswith("cmd:"):
                if not terminal_allowed(cand.detail[4:])["allowed"]:
                    continue
            est = self.learner.estimate(app or cand.app, cand.route)
            rate = self.learner.verification_rate(app or cand.app,
                                                  cand.route)
            # Expected cost: latency penalised by failure chance
            # (a fast route that usually fails verification loses).
            estimates[cand.route] = round(
                est * (1.0 + 2.0 * (1.0 - rate)), 1)
            usable.append(cand)
        if not usable:
            return RoutePlan(task, task_class, "human_lane", estimates,
                             "no verified computer route available; "
                             "human lane, never blank",
                             "human confirms completion", "human", [])
        usable.sort(key=lambda c: estimates[c.route])
        chosen = usable[0]
        mode = "human" if chosen.route in ("human_lane", "gui_clicks") \
            or (task_class == "service" and chosen.human_touch) \
            else "computer"
        if task_class == "service":
            reason = (f"service task stays human GUI; fastest "
                      f"verified in-surface route is {chosen.route} "
                      f"(~{estimates[chosen.route]:.0f}ms expected), "
                      "direct DOM/shortcut over cursor theatre")
        elif chosen.route == "human_lane":
            reason = f"human GUI necessary: {human_reason}"
        else:
            reason = (f"same output, faster computer route wins: "
                      f"{chosen.route} "
                      f"(~{estimates[chosen.route]:.0f}ms expected) "
                      "over GUI clicks")
        return RoutePlan(
            task, task_class, chosen.route, estimates, reason,
            evidence_required="read-back verification of result state",
            mode=mode,
            fallbacks=[c.route for c in usable[1:]])

    def execute(self, task: str, *, task_class: str = "machine",
                app: str = "", human_reason: str = "",
                background: bool = False,
                candidates: Optional[List[RouteCandidate]] = None,
                runner: Callable[[str], dict],
                cursor_before: tuple = (0, 0),
                cursor_after: Optional[Callable[[], tuple]] = None
                ) -> dict:
        """Run fastest route; on verification failure switch mode/
        route mid-task and fall back, learning latency each time.
        runner(route) -> {verified: bool, evidence: str,
        elapsed_ms?: float, human_reason?: str}"""
        plan = self.plan(task, task_class=task_class, app=app,
                         human_reason=human_reason,
                         background=background, candidates=candidates)
        attempts = []
        mode_switches = []
        current_mode = plan.mode
        for route in [plan.chosen] + plan.fallbacks:
            if route == "human_lane":
                attempts.append({"route": route,
                                 "status": "human_lane",
                                 "detail": plan.reason})
                return {"status": "human_lane", "plan": plan.to_dict(),
                        "attempts": attempts,
                        "mode_switches": mode_switches,
                        "detail": "paused for human; everything "
                                  "prepared, resume after"}
            started = time.perf_counter()
            try:
                outcome = runner(route) or {}
            except Exception as exc:
                outcome = {"verified": False, "evidence": str(exc)[:200]}
            elapsed = float(outcome.get(
                "elapsed_ms",
                (time.perf_counter() - started) * 1000.0))
            verified = bool(outcome.get("verified"))
            # Background routes must not move the cursor.
            cursor_moved = False
            if background and cursor_after is not None:
                cursor_moved = cursor_after() != cursor_before
                if cursor_moved:
                    verified = False
                    outcome["evidence"] = (
                        "cursor moved in background route: "
                        "violation, result not trusted")
            self.learner.record(app, route, elapsed, verified)
            attempts.append({"route": route, "verified": verified,
                             "elapsed_ms": round(elapsed, 1),
                             "evidence": str(outcome.get(
                                 "evidence", ""))[:300],
                             "cursor_moved": cursor_moved})
            if verified:
                return {"status": "done", "route": route,
                        "plan": plan.to_dict(), "attempts": attempts,
                        "mode_switches": mode_switches,
                        "evidence": outcome.get("evidence", "")}
            if outcome.get("human_reason") in HUMAN_ONLY_REASONS:
                mode_switches.append(
                    {"from": current_mode, "to": "human",
                     "reason": outcome["human_reason"],
                     "at_route": route})
                return {"status": "human_lane", "plan": plan.to_dict(),
                        "attempts": attempts,
                        "mode_switches": mode_switches,
                        "detail": f"switched to human mode mid-task: "
                                  f"{outcome['human_reason']}"}
            next_mode = "human" if route == "gui_clicks" else "computer"
            if next_mode != current_mode:
                mode_switches.append({"from": current_mode,
                                      "to": next_mode,
                                      "reason": "fallback",
                                      "at_route": route})
                current_mode = next_mode
        return {"status": "all_routes_failed", "plan": plan.to_dict(),
                "attempts": attempts, "mode_switches": mode_switches,
                "detail": "every route failed verification; human "
                          "lane next, never pretend done"}

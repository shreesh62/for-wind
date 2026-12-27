"""First-action warmup for the deterministic lanes.

Measured on the VM (speed round): warm parse is 0.2-1.9ms and
warm planner fastpath ~0.5ms, but the FIRST command per lane
paid 130-460ms of regex compilation and lazy-module imports
(schedule parse, greeting parse, first GoalPlanner plan via
desktop_routines).  Speed near talking means that cost must
not land on the user's first command.

This runs the pure deterministic matchers once, on a daemon
thread after the panel is constructed, so compilation happens
while idle instead of inside the first action.  It executes
nothing: parse/match/route only, no model call, no surface,
no side effect beyond the regex/module caches every later
command reuses.  One-shot per process; failures are counted
and reported in the result, never raised into boot.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List, Tuple

# Representative shapes per deterministic lane (general command
# forms, not test phrases): operator, schedule, status/control,
# toggle, memory, answer, arithmetic, scoped negation,
# Hinglish schedule, media/search.
_PARSE_SHAPES = (
    "open chrome",
    "remind me at 5pm to call mom",
    "status",
    "pause",
    "turn off voice",
    "remember that my favourite colour is blue",
    "hello jarvis",
    "what is the weather today",
    "what is 12 plus 7",
    "draft the email, do not send it",
    "kal subah 7 baje mujhe uthana",
    "play yellow on spotify",
    "schedule a meeting tomorrow at 10am",
    "open gmail and check my inbox",
    # Devanagari, compound and digit-bearing commands
    # (crazy72): each compiles lanes the ASCII shapes above
    # never reach, and the first real one paid for it.
    "\u0915\u094d\u0930\u094b\u092e \u0916\u094b\u0932\u094b \u0914\u0930 \u0917\u093e\u0928\u093e \u092c\u091c\u093e\u0913",
    "open chrome and play music and set volume to 40",
    "volume 40 kar do",
    # Long pasted text (speed28): pre-pays the consequential
    # span-gate derivation so the first long command does
    # not pay it inline.
    "please karo " * 60,
    # Messaging / settings-toggle / compound level lanes:
    # their planner alternations are the widest in the
    # system and the first real command paid ~0.7s of
    # compile for them even after warmup (speed audit).
    "message hello to alex on instagram",
    "wifi band karo",
    "brightness kami kara pan volume vadhav",
)
_ROUTE_SHAPES = ("open chrome", "play yellow on spotify",
                 "volume up", "open notepad")
_PLANNER_SHAPES = _ROUTE_SHAPES + (
    "message hello to alex on instagram",
    "wifi band karo",
    "brightness kami kara pan volume vadhav",
)

_lock = threading.Lock()
_started = False
_result: Dict[str, object] = {"state": "not_started"}


def warm_deterministic_lanes(
        sleep: Callable[[float], None] = time.sleep) -> dict:
    """Run the pure matchers once. Returns a typed summary."""
    started = time.perf_counter()
    done: List[str] = []
    failed: List[str] = []

    def _run(label: str, fn: Callable[[], object]) -> None:
        try:
            fn()
            done.append(label)
        except Exception as exc:  # noqa: BLE001 - counted, typed
            failed.append(f"{label}:{type(exc).__name__}")
        # Yield the GIL between shapes: warmup must never make
        # a real first command slower than the cold compile it
        # exists to pre-pay.
        try:
            sleep(0.001)
        except Exception as exc:  # noqa: BLE001 - pacing only
            note = f"pacing:{type(exc).__name__}"
            if note not in failed:
                failed.append(note)

    from friday.conversation.parser import parse
    for shape in _PARSE_SHAPES:
        _run("parse", lambda shape=shape: parse(shape))
    try:
        from friday.profile.fastpath import FastPathRouter
        router = FastPathRouter()
        for shape in _ROUTE_SHAPES:
            _run("fastpath",
                 lambda shape=shape: router.route(shape))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"fastpath:{type(exc).__name__}")
    try:
        # Planner fastpath/heuristic lanes: plan only, the
        # same pure matching the first scheduled/command
        # goal would otherwise compile inline.
        from friday.brain.planner import GoalPlanner
        planner = GoalPlanner()
        for shape in _PLANNER_SHAPES:
            _run("planner",
                 lambda shape=shape: planner.plan_sync(
                     shape, timeout_s=10.0))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"planner:{type(exc).__name__}")
    try:
        from friday.human.desktop_routines import \
            match_desktop_command
        for shape in _ROUTE_SHAPES:
            _run("desktop_match",
                 lambda shape=shape: match_desktop_command(shape))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"desktop_match:{type(exc).__name__}")
    return {
        "state": "done" if not failed else "partial",
        "warmed": len(done),
        "failed": failed,
        "elapsed_ms": round(
            (time.perf_counter() - started) * 1000.0, 1),
    }


def start_warmup_once() -> bool:
    """Spawn the one-shot warmup thread. True when spawned.

    Later calls are no-ops: a second PanelState in the same
    process reuses the already-warm caches.
    """
    global _started
    with _lock:
        if _started:
            return False
        _started = True
        _result.clear()
        _result.update({"state": "running"})

    def _target() -> None:
        outcome = warm_deterministic_lanes()
        with _lock:
            _result.clear()
            _result.update(outcome)

    thread = threading.Thread(
        target=_target, name="jarvis-warmup", daemon=True)
    try:
        thread.start()
    except Exception as exc:  # noqa: BLE001 - boot must not die
        with _lock:
            _result.clear()
            _result.update({
                "state": "failed",
                "failed": [f"spawn:{type(exc).__name__}"]})
        return False
    return True


def warmup_status() -> dict:
    with _lock:
        return dict(_result)


def _reset_for_tests() -> Tuple[bool, dict]:
    """Test seam: restore the not-started state, return prior."""
    global _started
    with _lock:
        prior = (_started, dict(_result))
        _started = False
        _result.clear()
        _result.update({"state": "not_started"})
        return prior

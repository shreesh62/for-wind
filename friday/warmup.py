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

import gc
import threading
import time
from typing import Callable, Dict, List, Tuple

# Representative shapes per deterministic lane (general command
# forms, not test phrases): operator, schedule, status/control,
# toggle, memory, answer, arithmetic, scoped negation,
# Hinglish schedule, media/search.
# Order matters (run32 coldboot): warmup now spawns at
# lifespan startup, so the first real command can land
# mid-warmup.  The lanes a first command most plausibly
# hits (status/time, arithmetic, greeting, open, weather)
# compile first; heavy planner alternations run last.
_PARSE_SHAPES = (
    "status",
    "what is 12 plus 7",
    "hello jarvis",
    "open chrome",
    "what is the weather today",
    "pause",
    "remind me at 5pm to call mom",
    "turn off voice",
    "remember that my favourite colour is blue",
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
    # not pay it inline.  Suite16: the 720-char shape left
    # the 5000-char paste lanes (single-token and repeated
    # words) cold, so warm that class too.
    "please karo " * 60,
    "x" * 2500,
    "the quick brown fox jumps over the lazy dog " * 55,
    # Long money paste (prod2-d): its semantic-arithmetic /
    # consequential span gates are not reached by the fox
    # shape, so the first pasted bill paid ~0.3-0.8s of gate
    # derivation inline even after warmup.  The shape must
    # be paste-length: a short money line never reaches the
    # arithmetic lane that derives those gates.
    "rs 500 and $20 and 10 percent discount " * 48,
    # Long dates paste (prod8-d): operator-adjacent digits
    # open the arithmetic lane and its span gates derive
    # on first use; pre-pay them like the money paste.
    "12/12/2026 " * 55,
    # Messaging / settings-toggle / compound level lanes:
    # their planner alternations are the widest in the
    # system and the first real command paid ~0.7s of
    # compile for them even after warmup (speed audit).
    "message hello to alex on instagram",
    "wifi band karo",
    "brightness kami kara pan volume vadhav",
    # File/email/timer/media/memory lanes (gaps-speed):
    # first delete-file plan still paid ~31ms of compile
    # after warmup, and these shapes reach lanes the
    # shapes above never compile.
    "delete the file report.txt",
    "send email to bob about the meeting",
    "set a timer for 10 minutes",
    "play despacito on youtube",
    "what is my favourite colour",
    "turn on bluetooth and open settings",
)
_ROUTE_SHAPES = ("open chrome", "play yellow on spotify",
                 "volume up", "open notepad")
_PLANNER_SHAPES = _ROUTE_SHAPES + (
    "message hello to alex on instagram",
    "wifi band karo",
    "brightness kami kara pan volume vadhav",
    "delete the file report.txt",
    "send email to bob about the meeting",
    "send email to bob",
    "set a timer for 10 minutes",
    # Novel research-and-save goal (prod13-c): the first
    # model-bound goal paid ~10s of heuristic/desktop lane
    # compilation inline (wall 13.7s vs model 3.0s) because
    # no warmup shape fell through every deterministic lane
    # to the model door. This shape compiles that fall-
    # through in the background; plan_sync with no router
    # still calls no model.
    "open brave, compare three ways to stop bathroom "
    "mirror fogging and save a summary to mirror-fog.md",
    "firefox ughad, pavsalyat bhinti olepana kami "
    "karnyache teen upay shodha ani summary "
    "olepana-tips.md madhe jatan kara",
)
# The two research-and-save shapes compile the novel-goal
# fall-through (heuristic + desktop lanes) that a first
# real research goal otherwise pays inline. They run
# early, right after the cheap plausible-first parse
# shapes, instead of last (prod19-c race: warmup still in
# parse/paste shapes when the first novel goal landed, so
# it paid ~10s of compile itself under load). The later
# planner loop skips them: warmed counts unchanged.
_EARLY_PLANNER_SHAPES = _PLANNER_SHAPES[-2:]
_EARLY_AFTER_PARSE = 14
# OperatorPlanner shapes (deep-gaps-d): the operator lane's
# first plan paid its own GoalParser/capability compile
# (~120ms measured) even after GoalPlanner warmup; plan()
# with no model router is pure matching, executes nothing.
_OPERATOR_SHAPES = _PLANNER_SHAPES + (
    "research laptops and create a report",
    "schedule a meeting tomorrow at 10am",
    "play despacito on youtube",
)

_lock = threading.Lock()
_started = False
_result: Dict[str, object] = {"state": "not_started"}

# Foreground preemption (boot-contention round): warmup is
# background work and must never compete with boot or a real
# command for the GIL/import locks.  Measured: spawning at
# PanelState construction start made create_app pay ~13s of
# lock-acquire waiting on the warmup thread's imports/regex
# compiles (boot-to-healthy 16-40s on the shared VM).
# Production therefore defers the spawn until the app is
# built, and any foreground command notes activity here so
# warmup yields between shapes while real work is recent.
_foreground_at = 0.0
# Quiet window is a lease covering a foreground command's
# cold-compile burst, not a momentary pause (prod14-c: a
# first novel goal racing warmup took 5.3s vs 1.2s cold
# alone because the 0.25s window expired mid-compile and
# warmup resumed competing for the GIL). The per-shape cap
# stays bounded so warmup still finishes under soak: after
# the cap it runs one shape, then yields again.
_FOREGROUND_QUIET_S = 1.5
_FOREGROUND_MAX_YIELD_S = 4.0
# Explicit foreground lease deadline (prod15-c): a single
# note at plan start plus the 1.5s quiet window still let
# warmup resume mid-burst -- measured first novel goal
# racing warmup 16.6s vs 4.0s cold alone on the shared VM,
# warmup compiling ~4,300 extra regexes during the goal.
# A heartbeat lease (below) renews while the foreground
# command is actually running; the lease itself is
# time-bounded, so warmup still finishes under soak.
# The bound must cover a whole cold-compile burst:
# prod20-c measured a first novel goal at 26.3s cold
# under load (2,253 regex compiles), so a 15s lease
# expired mid-burst and warmup resumed competing for
# the GIL for the rest of the compile. 45s covers the
# burst; the heartbeat still stops with the command.
_foreground_lease_until = 0.0
_FOREGROUND_LEASE_MAX_S = 60.0
# The warmup shapes themselves run the planner, which notes
# foreground activity; that self-note must not make warmup
# yield to itself. Marked per thread executing warmup.
_in_warmup = threading.local()


def note_foreground_activity(lease_s: float = 0.0) -> None:
    """Mark real foreground work; warmup yields around it.

    ``lease_s`` extends an explicit lease deadline (bounded
    by _FOREGROUND_LEASE_MAX_S from now) that warmup honours
    past the per-shape quiet cap; plain notes keep the
    bounded quiet-window behaviour."""
    if getattr(_in_warmup, "active", False):
        return
    global _foreground_at, _foreground_lease_until
    now = time.monotonic()
    _foreground_at = now
    if isinstance(lease_s, (int, float)) \
            and not isinstance(lease_s, bool) and lease_s > 0:
        _foreground_lease_until = max(
            _foreground_lease_until,
            now + min(float(lease_s),
                      _FOREGROUND_LEASE_MAX_S))


class foreground_lease:
    """Renew the foreground lease while a command runs.

    A daemon heartbeat re-notes every interval until exit
    or the bounded max duration, whichever first; a leaked
    or hung foreground command therefore cannot starve
    warmup forever. Warmup's own shapes never lease (the
    calling thread is marked), so warmup cannot yield to
    itself through the planner shapes it runs."""

    def __init__(self, max_s: float = 45.0,
                 interval_s: float = 0.4) -> None:
        self._max_s = max(0.1, min(float(max_s),
                                   _FOREGROUND_LEASE_MAX_S))
        self._interval_s = max(0.05, min(float(interval_s),
                                         2.0))
        self._stop = threading.Event()
        self._thread = None

    def _note(self) -> None:
        # Pacing only: a stubbed/older note callable that
        # rejects lease_s still gets the plain note.
        try:
            note_foreground_activity(
                lease_s=self._interval_s * 3)
        except TypeError:
            note_foreground_activity()

    def __enter__(self):
        if getattr(_in_warmup, "active", False):
            return self
        self._note()

        def _beat() -> None:
            deadline = time.monotonic() + self._max_s
            while not self._stop.wait(self._interval_s):
                if time.monotonic() >= deadline:
                    return
                self._note()

        self._thread = threading.Thread(
            target=_beat, name="jarvis-foreground-lease",
            daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> bool:
        self._stop.set()
        return False


def _compile_yield(
        sleep: Callable[[float], None] = time.sleep) -> None:
    """re_gate pacing hook: warmup yields mid-shape.

    Called on compile/gate cache misses. Only the warmup
    thread sleeps, only while a foreground lease is live,
    and bounded per call so a leaked lease (itself capped
    by _FOREGROUND_LEASE_MAX_S) cannot park warmup."""
    if not getattr(_in_warmup, "active", False):
        return
    deadline = time.monotonic() + _FOREGROUND_LEASE_MAX_S + 5.0
    while time.monotonic() < _foreground_lease_until \
            and time.monotonic() < deadline:
        sleep(0.01)


def _yield_to_foreground(
        sleep: Callable[[float], None]) -> None:
    deadline = time.monotonic() + _FOREGROUND_MAX_YIELD_S
    while True:
        now = time.monotonic()
        leased = now < _foreground_lease_until
        quiet = now - _foreground_at < _FOREGROUND_QUIET_S
        if not leased and not quiet:
            return
        if now >= deadline and not leased:
            return  # bounded: warmup still finishes under soak
        sleep(0.01)


def warm_deterministic_lanes(
        sleep: Callable[[float], None] = time.sleep) -> dict:
    """Run the pure matchers once. Returns a typed summary.

    GC is suspended only while a shape executes (run13
    shard6): the warmup thread's regex-compile allocations
    triggered a collection that access-violated on a native
    object while the main thread was importing
    pywinauto/comtypes, so the warmup thread must never be
    the thread that triggers collection.  Holding GC off
    across the foreground yields instead (run32 coldboot)
    left it disabled for up to the per-shape yield cap
    times every shape under continuous foreground work --
    the first real command then allocated with no
    collection at all.  Yields therefore run with the prior
    GC state restored; the warmup thread sleeps there and
    allocates nothing that could trigger a collection.
    """
    _in_warmup.active = True
    try:
        # Mid-shape compile yield (prod18-c): registering
        # is pacing only; a re_gate import failure must not
        # fail warmup.
        try:
            from friday.re_gate import set_compile_yield_hook
            set_compile_yield_hook(_compile_yield)
        except Exception:  # noqa: BLE001 - pacing only
            pass
        return _warm_deterministic_lanes(sleep)
    finally:
        _in_warmup.active = False


def _warm_deterministic_lanes(
        sleep: Callable[[float], None] = time.sleep) -> dict:
    started = time.perf_counter()
    done: List[str] = []
    failed: List[str] = []

    def _run(label: str, fn: Callable[[], object]) -> None:
        gc_was_enabled = gc.isenabled()
        if gc_was_enabled:
            gc.disable()
        try:
            fn()
            done.append(label)
        except Exception as exc:  # noqa: BLE001 - counted, typed
            failed.append(f"{label}:{type(exc).__name__}")
        finally:
            if gc_was_enabled:
                gc.enable()
        # Yield the GIL between shapes: warmup must never make
        # a real first command slower than the cold compile it
        # exists to pre-pay.  While foreground work is recent,
        # stay out of its way entirely (bounded per shape).
        try:
            _yield_to_foreground(sleep)
            sleep(0.001)
        except Exception as exc:  # noqa: BLE001 - pacing only
            note = f"pacing:{type(exc).__name__}"
            if note not in failed:
                failed.append(note)

    from friday.conversation.parser import parse
    for shape in _PARSE_SHAPES[:_EARLY_AFTER_PARSE]:
        _run("parse", lambda shape=shape: parse(shape))
    # Novel-goal fall-through early (see
    # _EARLY_PLANNER_SHAPES): a first research goal must
    # not wait behind paste-shape compiles for its lanes.
    try:
        from friday.brain.planner import GoalPlanner
        _early_planner = GoalPlanner()
        for shape in _EARLY_PLANNER_SHAPES:
            _run("planner",
                 lambda shape=shape:
                 _early_planner.plan_sync(
                     shape, timeout_s=10.0))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"planner:{type(exc).__name__}")
    for shape in _PARSE_SHAPES[_EARLY_AFTER_PARSE:]:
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
        from friday.human.desktop_routines import \
            match_desktop_command
        for shape in _ROUTE_SHAPES:
            _run("desktop_match",
                 lambda shape=shape: match_desktop_command(shape))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"desktop_match:{type(exc).__name__}")
    # Executor gate + substrate envelope + memory-key +
    # secret-scan lanes: pure functions the first real
    # command runs before any surface work; their regex
    # batteries compiled inline on that command.
    try:
        from friday.human.executor_core import (
            bypass_claim, classify_substrate_envelope,
            validate_plan)
        from friday.human.routines import RoutineStep
        # Bounded helper-subprocess lane the first executor
        # command spawns through (prod3-d): import it here,
        # not inline on that command.
        from friday.bounded_subprocess import (  # noqa: F401
            resolve_executable, run_bounded, scrubbed_env)
        step = RoutineStep("click", "Send")
        _run("executor_gate",
             lambda: bypass_claim(step, human=True))
        _run("executor_gate",
             lambda: validate_plan([step]))
        _run("executor_gate",
             lambda: classify_substrate_envelope(
                 {"ok": True, "data": {}}, 0))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"executor_gate:{type(exc).__name__}")
    try:
        from friday.brain.memory import (
            _favourite_key, _relation_identity_key,
            _subject_key)
        _run("memory_keys", lambda: _favourite_key(
            "my favourite colour is blue"))
        _run("memory_keys", lambda: _subject_key(
            "my city is Pune"))
        _run("memory_keys", lambda: _relation_identity_key(
            "Rahul mera dost hai"))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"memory_keys:{type(exc).__name__}")
    try:
        from friday.overlay.privacy import safe_text
        from friday.secrets_text import contains_secret, redact
        _run("secret_scan", lambda: contains_secret(
            "open chrome and play music"))
        _run("secret_scan", lambda: redact(
            "open chrome and play music"))
        _run("secret_scan", lambda: safe_text(
            "Clicking Compose", limit=72))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"secret_scan:{type(exc).__name__}")
    # Heavy planner/operator alternations last (run32
    # coldboot ordering, see _PARSE_SHAPES).
    try:
        # Planner fastpath/heuristic lanes: plan only, the
        # same pure matching the first scheduled/command
        # goal would otherwise compile inline.
        from friday.brain.planner import GoalPlanner
        planner = GoalPlanner()
        for shape in _PLANNER_SHAPES:
            if shape in _EARLY_PLANNER_SHAPES:
                continue  # already warmed early above
            _run("planner",
                 lambda shape=shape: planner.plan_sync(
                     shape, timeout_s=10.0))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(f"planner:{type(exc).__name__}")
    try:
        from friday.planner.operator_planner import \
            OperatorPlanner
        operator = OperatorPlanner()
        for shape in _OPERATOR_SHAPES:
            _run("operator_planner",
                 lambda shape=shape: operator.plan(shape))
    except Exception as exc:  # noqa: BLE001 - counted, typed
        failed.append(
            f"operator_planner:{type(exc).__name__}")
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
        # A crash outside the per-shape guards (e.g. the
        # parser import itself failing on a slow/broken
        # Windows install) must land as an honest failed
        # state, never "running" forever: boot diagnostics
        # and the cold-latency harness wait on this state.
        try:
            outcome = warm_deterministic_lanes()
        except Exception as exc:  # noqa: BLE001 - typed, counted
            outcome = {
                "state": "failed",
                "warmed": 0,
                "failed": [f"warmup:{type(exc).__name__}"],
            }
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

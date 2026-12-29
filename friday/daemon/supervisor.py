"""Crash-restart supervisor for daemon loops.

A loop that throws is restarted with exponential backoff; a
crash loop trips a circuit breaker instead of spinning the CPU
or filling logs. Clean stops never restart. All timing is
injectable so tests prove behaviour in milliseconds. The
bounded output tail below is a standalone sink for callers that
drain a stream; this module does not spawn or supervise
external programs, and no status here claims otherwise.

Honesty rules: a tripped loop only revives on an explicit
start/reset, diagnostics are redacted and bounded, and a hung
or failed loop is reported in its real state, never as healthy.
"""
from __future__ import annotations

import collections
import logging
import random
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, List, Optional

logger = logging.getLogger(__name__)

# Bounded tail of child stdout+stderr kept for status. The
# drain thread always consumes, so a flooding child can
# neither fill the parent's disk/terminal nor block on a
# full pipe; bytes beyond the cap are counted, not kept.
_OUTPUT_TAIL_BYTES = 65536


def _bounded_timeout(value, default: float) -> float:
    """Finite stop budget: inf/NaN would hang join/wait."""
    from friday.polling import bounded_seconds
    return bounded_seconds(value, default=default, maximum=3600.0)


def _note(exc: BaseException) -> str:
    """Redacted, bounded diagnostic; never raises, never raw."""
    try:
        from friday.exc_note import exc_note
        return exc_note(exc)
    except Exception:  # noqa: BLE001 - diagnostic must not fail
        return type(exc).__name__


def _finite_clock(clock) -> float:
    """Clock reading or raise: NaN/inf/string clocks would
    disable circuit breakers (failure windows never fill)."""
    import math
    value = clock()
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        raise RuntimeError("supervisor clock returned non-finite time")
    try:
        number = float(value)
    except OverflowError:
        raise RuntimeError(
            "supervisor clock returned non-finite time") from None
    if not math.isfinite(number):
        raise RuntimeError("supervisor clock returned non-finite time")
    return number


def _explicit_failure(result) -> bool:
    """Canonical verdict (memory.interfaces): a loop tick
    reporting failure in any spelling is a failed tick."""
    from friday.memory.interfaces import explicit_failure_payload
    return explicit_failure_payload(result)

@dataclass
class RestartPolicy:
    initial_backoff_s: float = 1.0
    max_backoff_s: float = 60.0
    max_restarts: int = 5          # inside the window
    window_s: float = 300.0
    stable_after_s: float = 120.0  # run this long = healthy again


def _sanitise_policy(policy: RestartPolicy) -> RestartPolicy:
    """A sanitised COPY: mutating the caller's policy (often
    shared across loops) or letting later caller edits change
    a running loop's breaker would both be silent surprises."""
    from friday.polling import bounded_seconds
    if not isinstance(policy, RestartPolicy):
        raise ValueError("restart policy is malformed")
    policy = replace(policy)
    policy.initial_backoff_s = max(0.01, bounded_seconds(
        policy.initial_backoff_s, default=1.0, maximum=3600.0))
    policy.max_backoff_s = max(
        policy.initial_backoff_s, bounded_seconds(
            policy.max_backoff_s, default=60.0, maximum=86400.0))
    # Strict: "2"/2.9/True are corrupt policy, not a restart cap.
    restarts = policy.max_restarts if isinstance(
        policy.max_restarts, int) and not isinstance(
        policy.max_restarts, bool) else 5
    policy.max_restarts = max(0, min(1000, restarts))
    # NaN/zero window or stable_after would silently disable
    # the breaker (every run instantly "stable", failure
    # history cleared before it can ever trip).
    policy.window_s = bounded_seconds(
        policy.window_s, default=300.0, maximum=86400.0) or 300.0
    policy.stable_after_s = bounded_seconds(
        policy.stable_after_s, default=120.0,
        maximum=86400.0) or 120.0
    return policy


def _jittered(backoff: float,
              rng: Optional[Callable[[], float]]) -> float:
    """Full jitter in [backoff/2, backoff]: loops/children
    that fail together must not retry in lockstep, and the
    nominal backoff stays a hard upper bound. A broken rng
    degrades to the nominal backoff, never to a spin."""
    try:
        frac = float((rng or random.random)())
    except Exception:  # noqa: BLE001
        return backoff
    if frac != frac:  # NaN
        return backoff
    frac = min(1.0, max(0.0, frac))
    return backoff * (0.5 + 0.5 * frac)


@dataclass
class SupervisedLoop:
    name: str
    fn: Callable[[], Any]
    interval_s: float
    policy: RestartPolicy = field(default_factory=RestartPolicy)
    state: str = "stopped"         # running|backoff|tripped|stopped|hung
    restarts: int = 0
    failures: int = 0
    last_error: str = ""
    last_run: Optional[float] = None
    next_run: Optional[float] = None
    # Delay before the first tick on a delayed start; None
    # means the full interval (legacy behaviour). Loops whose
    # work is due at boot (scheduler, control) set 0 so a
    # delayed start does not strand due work for an interval.
    first_delay_s: Optional[float] = None

    def to_dict(self) -> dict:
        # Fields are mutable after registration: status must
        # stay bounded/redacted/finite whatever was assigned.
        import math
        try:
            from friday.daemon.logs import redact as _redact
        except Exception:  # noqa: BLE001
            _redact = lambda t: "[redacted]"  # noqa: E731

        def _num(value):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return None
            try:
                number = float(value)
            except (OverflowError, ValueError):
                return None
            return number if math.isfinite(number) else None

        def _count(value):
            return value if isinstance(value, int) and not \
                isinstance(value, bool) and 0 <= value <= 10 ** 9 \
                else 0

        def _text(value, cap):
            try:
                text = value if isinstance(value, str) else str(value)
            except Exception:  # noqa: BLE001
                text = "<withheld>"
            return _redact(text[:200000])[:cap]

        state = self.state if self.state in (
            "running", "backoff", "tripped", "stopped",
            "hung") else "unknown"
        return {"name": _text(self.name, 200),
                "interval_s": _num(self.interval_s),
                "state": state,
                "restarts": _count(self.restarts),
                "failures": _count(self.failures),
                "last_error": _text(self.last_error, 500),
                "last_run": _num(self.last_run),
                "next_run": _num(self.next_run),
                "first_delay_s": _num(self.first_delay_s)}


class LoopSupervisor:
    """Runs interval loops in threads; restarts crashed ones."""

    def __init__(self, *, clock: Callable[[], float] = time.time,
                 sleeper: Optional[Callable] = None,
                 on_event: Optional[Callable[[dict], None]] = None,
                 rng: Optional[Callable[[], float]] = None):
        self.clock = clock
        # Injected sleeper replaces the interruptible wait
        # (fake clocks in tests); stop then takes effect when
        # the sleeper returns. It was previously accepted and
        # silently ignored.
        self.sleeper = sleeper
        self.rng = rng
        self.on_event = on_event or (lambda event: None)
        self.loops: dict = {}
        self._threads: dict = {}
        self._stop = threading.Event()
        self._failure_times: dict = {}
        self._lifecycle = threading.RLock()
        self.last_emit_error: str = ""
        self.last_start_error: str = ""
        self.last_stop_error: str = ""
        self._ever_started = False

    # -- registration ------------------------------------------------
    def add(self, name: str, fn: Callable[[], Any],
            interval_s: float, *,
            policy: Optional[RestartPolicy] = None,
            first_delay_s: Optional[float] = None) -> SupervisedLoop:
        if not isinstance(name, str) or not name.strip() \
                or len(name) > 200:
            raise ValueError("loop name must be a non-empty string")
        if name not in self.loops and len(self.loops) >= 200:
            raise ValueError("loop registry full (200)")
        if not callable(fn):
            raise ValueError(f"loop {name!r} fn is not callable")
        with self._lifecycle:
            existing = self._threads.get(name)
            if name in self.loops and existing is not None \
                    and existing.is_alive():
                # Replacing a live loop silently orphaned the
                # old thread and the new fn never ran.
                raise ValueError(
                    f"loop {name!r} is already running; stop "
                    "the supervisor before replacing it")
            # Bounded pacing (poll14): Event.wait(nan/negative)
            # returns at once and would busy-spin the loop; a
            # corrupt backoff must not crash/hang the restart path.
            from friday.polling import bounded_seconds
            policy = _sanitise_policy(policy or RestartPolicy())
            loop = SupervisedLoop(
                name, fn,
                # Floor: a tiny positive interval (1e-9) passes
                # bounded_seconds and busy-spins the loop thread.
                max(0.05, bounded_seconds(
                    interval_s, default=60.0, maximum=86400.0)
                    or 60.0),
                policy,
                first_delay_s=None if first_delay_s is None
                else bounded_seconds(
                    first_delay_s, default=0.0,
                    maximum=86400.0))
            self.loops[name] = loop
            self._failure_times[name] = []
            self._threads.pop(name, None)
            if self.running and not self._stop.is_set():
                # Added to a live supervisor: start it now or
                # it would sit "stopped" until the next start()
                # nobody may ever call.
                self._spawn(loop, first_delay=False)
            return loop

    def _spawn(self, loop: SupervisedLoop, first_delay: bool) -> None:
        thread = threading.Thread(
            target=self._run, args=(loop, first_delay),
            name=f"jarvis-{loop.name}"[:64], daemon=True)
        self._threads[loop.name] = thread
        try:
            thread.start()
        except Exception as exc:  # noqa: BLE001
            # A loop that never started must not read as
            # stopped-and-fine while siblings run.
            loop.state = "tripped"
            loop.next_run = None
            loop.last_error = f"thread start failed: {_note(exc)}"
            raise

    def start(self, *, first_tick_delay: bool = True) -> None:
        """Start every loop. An explicit start is an operator
        restart: tripped loops revive with a cleared failure
        window instead of re-tripping on their first failure
        (or, previously, reviving with stale history)."""
        with self._lifecycle:
            self._stop.clear()
            self._ever_started = True
            self.last_start_error = ""
            failed = []
            for loop in list(self.loops.values()):
                if loop.name in self._threads and \
                        self._threads[loop.name].is_alive():
                    continue
                if loop.state == "tripped":
                    loop.failures = 0
                    self._failure_times[loop.name] = []
                loop.state = "stopped"
                loop.next_run = None
                try:
                    self._spawn(loop, first_tick_delay is True)
                except Exception:  # noqa: BLE001 - recorded in _spawn
                    failed.append(loop.name)
            if failed:
                self.last_start_error = (
                    "loops failed to start: " + ", ".join(failed))
                logger.warning("supervisor %s", self.last_start_error)
                raise RuntimeError(self.last_start_error)

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop; True only when every loop thread is verified
        dead within the budget. A loop calling stop() on its
        own supervisor cannot join itself: it is reported
        not-yet-verified (False) and exits when its fn
        returns, since the stop flag is set."""
        with self._lifecycle:
            self._stop.set()
            self.last_stop_error = ""
            deadline = time.monotonic() + _bounded_timeout(timeout, 5.0)
            current = threading.current_thread()
            threads = list(self._threads.values())
            for thread in threads:
                if thread is current:
                    continue
                thread.join(
                    timeout=max(0.0, deadline - time.monotonic()))
            ok = True
            for loop in list(self.loops.values()):
                thread = self._threads.get(loop.name)
                if thread is not None and thread.is_alive():
                    ok = False
                    if thread is not current:
                        loop.state = "hung"
                        loop.next_run = None
                elif loop.state != "tripped":
                    loop.state = "stopped"
                    loop.next_run = None
            if not ok:
                self.last_stop_error = (
                    "loop thread(s) still alive after stop")
                logger.warning("supervisor %s", self.last_stop_error)
            return ok

    @property
    def running(self) -> bool:
        return any(t.is_alive()
                   for t in list(self._threads.values()))

    def _emit(self, loop: SupervisedLoop, event: str) -> None:
        # Loop names are caller text, possibly secret-shaped:
        # events/logs carry the redacted name like status().
        try:
            from friday.daemon.logs import redact as _redact_name
            _safe_name = _redact_name(str(loop.name)[:10000])[:200]
        except Exception:  # noqa: BLE001
            _safe_name = "[redacted]"
        try:
            self.on_event({"loop": _safe_name, "event": event,
                           "state": loop.state,
                           "restarts": loop.restarts,
                           "error": loop.last_error,
                           "ts": _finite_clock(self.clock)})
        except Exception as exc:  # noqa: BLE001
            # Event sink failure is recorded, never silent:
            # loop state still stands, but nobody may claim
            # the event was delivered.
            self.last_emit_error = f"{event} for {_safe_name}: {_note(exc)}"
            logger.warning("supervisor emit failed: %s",
                           self.last_emit_error)

    def _wait(self, seconds: float) -> bool:
        """True when stop was requested. Honours an injected
        sleeper (fake clock); otherwise interruptible."""
        if self.sleeper is not None:
            self.sleeper(seconds)
            return self._stop.is_set()
        return self._stop.wait(seconds)

    def _run(self, loop: SupervisedLoop, first_delay: bool) -> None:
        policy = loop.policy
        backoff = policy.initial_backoff_s
        try:
            if first_delay:
                delay = loop.interval_s \
                    if loop.first_delay_s is None \
                    else loop.first_delay_s
                if delay > 0:
                    loop.next_run = _finite_clock(self.clock) + delay
                    if self._wait(delay):
                        loop.state = "stopped"
                        loop.next_run = None
                        return
            while not self._stop.is_set():
                # Fields are mutable after registration: a
                # corrupt interval/policy assigned later must
                # not busy-spin or disable the breaker.
                from friday.polling import bounded_seconds
                loop.interval_s = max(0.05, bounded_seconds(
                    loop.interval_s, default=60.0,
                    maximum=86400.0) or 60.0)
                policy = loop.policy = _sanitise_policy(
                    loop.policy) if isinstance(
                        loop.policy, RestartPolicy) else \
                    _sanitise_policy(RestartPolicy())
                loop.state = "running"
                loop.next_run = None
                started = _finite_clock(self.clock)
                try:
                    if _explicit_failure(loop.fn()):
                        # An explicit failure is a failed tick,
                        # not a healthy one that resets the
                        # breaker.
                        raise RuntimeError(
                            "loop function reported failure")
                except Exception as exc:  # noqa: BLE001 - supervised
                    loop.last_error = _note(exc)
                    if self._stop.is_set():
                        # Shutdown noise, not a crash: never
                        # schedule a restart or trip the
                        # breaker on the way out.
                        break
                    loop.failures += 1
                    now = _finite_clock(self.clock)
                    if now - started >= policy.stable_after_s:
                        # Ran healthy for a long stretch before
                        # failing: old failures and the grown
                        # backoff no longer describe this loop.
                        self._failure_times[loop.name] = []
                        backoff = policy.initial_backoff_s
                    times = [t for t in self._failure_times[loop.name]
                             if 0 <= now - t < policy.window_s] + [now]
                    self._failure_times[loop.name] = times
                    if len(times) > policy.max_restarts:
                        loop.state = "tripped"
                        loop.next_run = None
                        self._emit(loop, "circuit_open")
                        return
                    loop.restarts += 1
                    loop.state = "backoff"
                    delay = _jittered(backoff, self.rng)
                    loop.next_run = now + delay
                    self._emit(loop, "restart_scheduled")
                    if self._wait(delay):
                        break
                    backoff = min(backoff * 2, policy.max_backoff_s)
                    continue
                loop.last_run = _finite_clock(self.clock)
                loop.failures = 0
                if _finite_clock(self.clock) - started >= policy.stable_after_s:
                    backoff = policy.initial_backoff_s
                    self._failure_times[loop.name] = []
                loop.next_run = _finite_clock(self.clock) + loop.interval_s
                if self._wait(loop.interval_s):
                    break
        except BaseException as exc:  # noqa: BLE001
            # SystemExit/KeyboardInterrupt from fn, or a broken
            # clock/sleeper: the thread is ending either way,
            # so state must not stay "running" forever.
            loop.last_error = _note(exc)
            loop.next_run = None
            if isinstance(exc, Exception):
                loop.state = "tripped"
                self._emit(loop, "loop_failed")
                return
            loop.state = "tripped"
            self._emit(loop, "loop_failed")
            raise
        loop.state = "stopped"
        loop.next_run = None

    def status(self) -> dict:
        # Loop names are caller text and can be secret-shaped;
        # the dict key must be redacted like to_dict's name,
        # without colliding distinct loops into one entry.
        try:
            from friday.daemon.logs import redact as _redact
        except Exception:  # noqa: BLE001
            _redact = lambda text: "[redacted]"  # noqa: E731
        out: dict = {}
        for name, loop in list(self.loops.items()):
            entry = loop.to_dict()
            key = _redact(str(name)[:10000])[:200] or "loop"
            if key in out:
                # Suffix must itself be unused: "x", "x#2",
                # then a second "x" used to overwrite "x#2".
                suffix = len(out)
                while f"{key}#{suffix}" in out:
                    suffix += 1
                key = f"{key}#{suffix}"
            out[key] = entry
        return out

    def reset_tripped(self) -> List[str]:
        with self._lifecycle:
            reset = []
            for loop in list(self.loops.values()):
                if loop.state == "tripped":
                    loop.state = "stopped"
                    loop.failures = 0
                    loop.next_run = None
                    self._failure_times[loop.name] = []
                    reset.append(loop.name)
            if reset and self._ever_started \
                    and not self._stop.is_set():
                # Never-started: resetting must not start loops
                # nobody asked to run.
                self.start(first_tick_delay=False)
            return reset


class _OutputTail:
    """Bounded child-output sink drained by its own thread."""

    def __init__(self, stream):
        self._chunks: collections.deque = collections.deque()
        self._kept = 0
        self.total_bytes = 0
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._drain, args=(stream,),
            name="jarvis-child-output", daemon=True)
        self._thread.start()

    def _drain(self, stream) -> None:
        try:
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    return
                if isinstance(chunk, str):
                    chunk = chunk.encode("utf-8", "replace")
                if not isinstance(chunk, (bytes, bytearray)):
                    return
                chunk = bytes(chunk)
                with self._lock:
                    self.total_bytes += len(chunk)
                    self._chunks.append(chunk)
                    self._kept += len(chunk)
                    while self._kept > _OUTPUT_TAIL_BYTES \
                            and len(self._chunks) > 1:
                        self._kept -= len(self._chunks.popleft())
                    if self._kept > _OUTPUT_TAIL_BYTES:
                        only = self._chunks[0][-_OUTPUT_TAIL_BYTES:]
                        self._chunks[0] = only
                        self._kept = len(only)
        except Exception:  # noqa: BLE001 - pipe closed under us
            return

    def join(self, timeout: float = 2.0) -> None:
        # Bounded: a grandchild inheriting the pipe can hold
        # EOF open long after the child exits. Corrupt timeouts
        # (NaN/inf/string) fall back, never hang/raise.
        import math
        try:
            _finite = math.isfinite(float(timeout)) if isinstance(
                timeout, (int, float)) else False
        except OverflowError:
            _finite = False
        if isinstance(timeout, bool) or not isinstance(
                timeout, (int, float)) or not _finite:
            timeout = 2.0
        self._thread.join(timeout=max(0.0, min(30.0, float(timeout))))

    def tail_text(self, limit: int = 2000) -> str:
        # limit=0/-5 previously returned (almost) the whole tail.
        if isinstance(limit, bool) or not isinstance(limit, int) \
                or limit <= 0:
            return ""
        limit = min(limit, _OUTPUT_TAIL_BYTES)
        with self._lock:
            data = b"".join(self._chunks)
        text = data[-limit:].decode("utf-8", "replace")
        # Child output is untrusted diagnostic text: a
        # secret it printed must not ride out in status.
        try:
            from friday.daemon.logs import redact as _redact_tail
            return _redact_tail(text)[:limit]
        except Exception:  # noqa: BLE001
            return "[withheld]"



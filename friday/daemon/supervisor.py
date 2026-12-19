"""Crash-restart supervisor for daemon loops and child processes.

A loop that throws is restarted with exponential backoff; a
crash loop trips a circuit breaker instead of spinning the CPU
or filling logs. A child process that exits unexpectedly is
restarted the same way. Clean stops never restart. All timing
is injectable so tests prove behaviour in milliseconds.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional


@dataclass
class RestartPolicy:
    initial_backoff_s: float = 1.0
    max_backoff_s: float = 60.0
    max_restarts: int = 5          # inside the window
    window_s: float = 300.0
    stable_after_s: float = 120.0  # run this long = healthy again


@dataclass
class SupervisedLoop:
    name: str
    fn: Callable[[], Any]
    interval_s: float
    policy: RestartPolicy = field(default_factory=RestartPolicy)
    state: str = "stopped"         # running|backoff|tripped|stopped
    restarts: int = 0
    failures: int = 0
    last_error: str = ""
    last_run: Optional[float] = None
    next_run: Optional[float] = None

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "name", "interval_s", "state", "restarts", "failures",
            "last_error", "last_run", "next_run")}


class LoopSupervisor:
    """Runs interval loops in threads; restarts crashed ones."""

    def __init__(self, *, clock: Callable[[], float] = time.time,
                 sleeper: Optional[Callable] = None,
                 on_event: Optional[Callable[[dict], None]] = None):
        self.clock = clock
        self.on_event = on_event or (lambda event: None)
        self.loops: dict = {}
        self._threads: dict = {}
        self._stop = threading.Event()
        self._failure_times: dict = {}

    def add(self, name: str, fn: Callable[[], Any],
            interval_s: float, *,
            policy: Optional[RestartPolicy] = None) -> SupervisedLoop:
        loop = SupervisedLoop(name, fn, interval_s,
                              policy or RestartPolicy())
        self.loops[name] = loop
        self._failure_times[name] = []
        return loop

    def start(self, *, first_tick_delay: bool = True) -> None:
        self._stop.clear()
        for loop in self.loops.values():
            if loop.name in self._threads and \
                    self._threads[loop.name].is_alive():
                continue
            thread = threading.Thread(
                target=self._run, args=(loop, first_tick_delay),
                name=f"jarvis-{loop.name}", daemon=True)
            self._threads[loop.name] = thread
            thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        deadline = time.monotonic() + timeout
        for thread in self._threads.values():
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        for loop in self.loops.values():
            thread = self._threads.get(loop.name)
            if thread is not None and thread.is_alive():
                loop.state = "hung"
            elif loop.state != "tripped":
                loop.state = "stopped"

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads.values())

    def _emit(self, loop: SupervisedLoop, event: str) -> None:
        try:
            self.on_event({"loop": loop.name, "event": event,
                           "state": loop.state,
                           "restarts": loop.restarts,
                           "error": loop.last_error,
                           "ts": self.clock()})
        except Exception:
            pass

    def _run(self, loop: SupervisedLoop, first_delay: bool) -> None:
        policy = loop.policy
        backoff = policy.initial_backoff_s
        if first_delay:
            if self._stop.wait(loop.interval_s):
                loop.state = "stopped"
                return
        while not self._stop.is_set():
            loop.state = "running"
            started = self.clock()
            try:
                loop.fn()
                loop.last_run = self.clock()
                loop.failures = 0
                if self.clock() - started >= policy.stable_after_s:
                    backoff = policy.initial_backoff_s
                    self._failure_times[loop.name] = []
            except Exception as exc:
                loop.failures += 1
                loop.last_error = f"{type(exc).__name__}: {exc}"
                now = self.clock()
                times = [t for t in self._failure_times[loop.name]
                         if now - t < policy.window_s] + [now]
                self._failure_times[loop.name] = times
                if len(times) > policy.max_restarts:
                    loop.state = "tripped"
                    self._emit(loop, "circuit_open")
                    return
                loop.restarts += 1
                loop.state = "backoff"
                loop.next_run = now + backoff
                self._emit(loop, "restart_scheduled")
                if self._stop.wait(backoff):
                    break
                backoff = min(backoff * 2, policy.max_backoff_s)
                continue
            loop.next_run = self.clock() + loop.interval_s
            if self._stop.wait(loop.interval_s):
                break
        loop.state = "stopped"

    def status(self) -> dict:
        return {name: loop.to_dict()
                for name, loop in self.loops.items()}

    def reset_tripped(self) -> List[str]:
        reset = []
        for loop in self.loops.values():
            if loop.state == "tripped":
                loop.state = "stopped"
                loop.failures = 0
                self._failure_times[loop.name] = []
                reset.append(loop.name)
        if reset and not self._stop.is_set():
            self.start(first_tick_delay=False)
        return reset


class ProcessSupervisor:
    """Restart a child process on crash; stop means stop."""

    def __init__(self, argv: List[str], *,
                 policy: Optional[RestartPolicy] = None,
                 popen_factory: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 on_event: Optional[Callable[[dict], None]] = None):
        self.argv = list(argv)
        self.policy = policy or RestartPolicy()
        self._popen = popen_factory
        self.clock = clock
        self.sleep = sleep
        self.on_event = on_event or (lambda event: None)
        self.restarts = 0
        self.state = "stopped"
        self.last_exit: Optional[int] = None
        self._stop = threading.Event()
        self._proc = None
        self._thread: Optional[threading.Thread] = None

    def _spawn(self):
        if self._popen is not None:
            return self._popen(self.argv)
        import subprocess
        return subprocess.Popen(self.argv)

    def run_forever(self) -> str:
        """Blocking supervise loop (daemon main / tests)."""
        backoff = self.policy.initial_backoff_s
        failure_times: List[float] = []
        while not self._stop.is_set():
            self.state = "running"
            started = self.clock()
            try:
                self._proc = self._spawn()
            except Exception as exc:
                self.state = "tripped"
                self.on_event({"event": "spawn_failed",
                               "error": f"{type(exc).__name__}: {exc}"})
                return "spawn_failed"
            self.on_event({"event": "started",
                           "pid": getattr(self._proc, "pid", None)})
            code = self._proc.wait()
            self.last_exit = code
            if self._stop.is_set():
                self.state = "stopped"
                return "stopped"
            if code == 0:
                self.state = "exited_clean"
                return "exited_clean"
            now = self.clock()
            if now - started >= self.policy.stable_after_s:
                failure_times = []
                backoff = self.policy.initial_backoff_s
            failure_times = [t for t in failure_times
                             if now - t < self.policy.window_s] + [now]
            if len(failure_times) > self.policy.max_restarts:
                self.state = "tripped"
                self.on_event({"event": "circuit_open",
                               "exit": code})
                return "tripped"
            self.restarts += 1
            self.state = "backoff"
            self.on_event({"event": "restart_scheduled",
                           "exit": code, "backoff_s": backoff,
                           "restarts": self.restarts})
            self.sleep(backoff)
            backoff = min(backoff * 2, self.policy.max_backoff_s)
        self.state = "stopped"
        return "stopped"

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(
            target=self.run_forever, name="jarvis-supervisor",
            daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def status(self) -> dict:
        return {"argv": self.argv, "state": self.state,
                "restarts": self.restarts,
                "last_exit": self.last_exit,
                "pid": getattr(self._proc, "pid", None)}

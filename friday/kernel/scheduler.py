"""Ch 17/20 — CognitiveScheduler: adaptive tick loop in a daemon thread."""

from __future__ import annotations

import logging
import math
import threading
from typing import Callable

logger = logging.getLogger(__name__)

# Floor: a positive-but-tiny interval (1e-9) is a busy-spin,
# not a schedule. Cap: a huge interval is a stopped loop
# pretending to run.
_MIN_INTERVAL_FLOOR = 0.001
_MAX_INTERVAL_CAP = 60.0


class CognitiveScheduler:
    """Runs a tick callback continuously in a daemon thread.

    The interval adapts: it shrinks while work is happening and grows
    (up to max_interval) while idle, so an idle kernel is cheap.

    Lifecycle honesty: start() never spawns a second loop while
    a previous thread is alive (including one that outlived a
    stop timeout); stop() returns whether the thread actually
    stopped and keeps `running` truthful until it has.
    """

    def __init__(
        self,
        on_tick: Callable[[], bool],
        min_interval: float = 0.005,
        max_interval: float = 0.25,
    ) -> None:
        if not callable(on_tick):
            raise TypeError("on_tick must be callable")
        self._on_tick = on_tick
        # Local sanitise (kernel import boundary): corrupt
        # intervals must not busy-spin the tick loop (poll14).
        def _bound(value, default):
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float)):
                return default
            try:
                if math.isnan(float(value)) or value <= 0:
                    return default
            except OverflowError:
                return default  # huge int is corrupt config
            return max(_MIN_INTERVAL_FLOOR,
                       min(float(value), _MAX_INTERVAL_CAP))

        self._min_interval = _bound(min_interval, 0.005)
        self._max_interval = max(
            self._min_interval, _bound(max_interval, 0.25))
        self._interval = self._min_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tick_errors = 0
        self._lifecycle_lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def tick_errors(self) -> int:
        value = self._tick_errors
        return value if isinstance(value, int) \
            and not isinstance(value, bool) \
            and 0 <= value <= 10 ** 12 else -1

    def start(self) -> None:
        with self._lifecycle_lock:
            if self.running:
                return
            self._stop.clear()
            self._interval = self._min_interval
            self._thread = threading.Thread(
                target=self._loop, name="friday-kernel-scheduler",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> bool:
        """Signal stop and wait up to `timeout`. Returns True
        only when the loop thread has actually finished; on
        timeout (or when called from the tick itself, which
        cannot join itself) returns False and `running` stays
        truthful, so a later start() cannot spawn a parallel
        loop beside the zombie."""
        try:
            _finite = math.isfinite(float(timeout)) if isinstance(
                timeout, (int, float)) else False
        except OverflowError:
            _finite = False
        if isinstance(timeout, bool) \
                or not isinstance(timeout, (int, float)) \
                or not _finite or float(timeout) < 0:
            raise ValueError("timeout must be a finite number >= 0")
        timeout = min(float(timeout), _MAX_INTERVAL_CAP)
        self._stop.set()
        thread = self._thread
        if thread is None:
            return True
        if thread is threading.current_thread():
            return False
        thread.join(timeout=timeout)
        if thread.is_alive():
            return False
        with self._lifecycle_lock:
            if self._thread is thread:
                self._thread = None
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                had_work = self._on_tick()
            except Exception as exc:  # noqa: BLE001
                self._tick_errors = min(
                    (self._tick_errors if isinstance(
                        self._tick_errors, int)
                     and not isinstance(self._tick_errors, bool)
                     and 0 <= self._tick_errors <= 10 ** 12
                     else 0) + 1, 10 ** 12)
                logger.warning("Kernel tick failed: %s",
                               type(exc).__name__)
                had_work = False
            except BaseException:
                # KeyboardInterrupt/SystemExit in a tick: count
                # and log it, then let the thread die visibly
                # (running goes False) instead of silently.
                self._tick_errors = min(
                    (self._tick_errors if isinstance(
                        self._tick_errors, int)
                     and not isinstance(self._tick_errors, bool)
                     and 0 <= self._tick_errors <= 10 ** 12
                     else 0) + 1, 10 ** 12)
                logger.warning("Kernel tick raised BaseException")
                raise
            # Re-sanitise every iteration: post-construction
            # mutation (NaN/inf/string intervals) must not
            # busy-spin, hang, or crash the wait.
            def _bound(value, default):
                if isinstance(value, bool) or not isinstance(
                        value, (int, float)):
                    return default
                try:
                    if math.isnan(float(value)) or value <= 0:
                        return default
                except OverflowError:
                    return default
                return max(_MIN_INTERVAL_FLOOR,
                           min(float(value), _MAX_INTERVAL_CAP))

            self._min_interval = _bound(self._min_interval, 0.005)
            self._max_interval = max(
                self._min_interval, _bound(self._max_interval, 0.25))
            self._interval = _bound(self._interval, self._min_interval)
            if had_work is True:
                self._interval = self._min_interval
            else:
                self._interval = min(self._interval * 1.5,
                                     self._max_interval)
            self._stop.wait(self._interval)

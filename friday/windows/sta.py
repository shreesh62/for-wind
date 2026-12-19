"""STA worker pool: COM/UIA objects live on dedicated STA threads.

The one rule that prevents most random-hang bugs: never share COM
pointers across threads. Each adapter owns an STA thread with a
message pump (CoInitializeEx apartment-threaded on Windows); asyncio
or callers talk to it through a queue. A watchdog deadline turns a
hung target app into a fallback, never a frozen JARVIS.
"""

from __future__ import annotations

import concurrent.futures
import queue
import threading
from typing import Any, Callable, Optional

from friday.windows.probes import is_windows


class ComTimeout(TimeoutError):
    """A COM/UIA call exceeded its deadline; degrade to fallback."""


class StaWorker:
    """One STA thread. init_hook is injectable for fakes in tests."""

    def __init__(self, name: str = "sta",
                 init_hook: Optional[Callable[[], Any]] = None,
                 uninit_hook: Optional[Callable[[Any], None]] = None):
        self.name = name
        self._init_hook = init_hook or self._default_init
        self._uninit_hook = uninit_hook or self._default_uninit
        self._queue: "queue.Queue" = queue.Queue()
        self._thread = threading.Thread(
            target=self._run, name=f"jarvis-{name}", daemon=True)
        self._started = False
        self.apartment_state: Any = None

    @staticmethod
    def _default_init() -> Any:
        if is_windows():
            import ctypes
            # COINIT_APARTMENTTHREADED = 0x2
            ctypes.windll.ole32.CoInitializeEx(None, 0x2)
            return "STA"
        return "fake-STA"

    @staticmethod
    def _default_uninit(state: Any) -> None:
        if is_windows() and state == "STA":
            import ctypes
            ctypes.windll.ole32.CoUninitialize()

    def start(self) -> "StaWorker":
        if not self._started:
            self._started = True
            self._thread.start()
        return self

    def _run(self) -> None:
        self.apartment_state = self._init_hook()
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                fn, future = item
                if future.cancelled():
                    continue
                try:
                    result = fn()
                except BaseException as exc:  # propagate to caller
                    if not future.cancelled():
                        future.set_exception(exc)
                else:
                    if not future.cancelled():
                        future.set_result(result)
        finally:
            self._uninit_hook(self.apartment_state)

    def submit(self, fn: Callable[[], Any]) -> concurrent.futures.Future:
        self.start()
        future: concurrent.futures.Future = concurrent.futures.Future()
        self._queue.put((fn, future))
        return future

    def call(self, fn: Callable[[], Any], *,
             timeout: float = 10.0) -> Any:
        """Run fn on the STA thread with a watchdog deadline."""
        future = self.submit(fn)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise ComTimeout(
                f"{self.name}: call exceeded {timeout}s deadline; "
                "target app hung, degrade to fallback") from None

    def stop(self) -> None:
        if self._started:
            self._queue.put(None)
            self._thread.join(timeout=2.0)
            self._started = False


class StaPool:
    """Named STA workers, one per adapter surface."""

    def __init__(self, **worker_kwargs: Any):
        self._workers: dict = {}
        self._kwargs = worker_kwargs
        self._lock = threading.Lock()

    def worker(self, name: str) -> StaWorker:
        with self._lock:
            if name not in self._workers:
                self._workers[name] = StaWorker(name, **self._kwargs)
            return self._workers[name]

    def call(self, surface: str, fn: Callable[[], Any], *,
             timeout: float = 10.0) -> Any:
        return self.worker(surface).call(fn, timeout=timeout)

    def stop_all(self) -> None:
        for w in list(self._workers.values()):
            w.stop()
        self._workers.clear()

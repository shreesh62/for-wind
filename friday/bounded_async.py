"""Run a coroutine synchronously with a real resource bound.

Several lanes (bridge conversation, goal executor, requirement
discovery, decomposition) need "await this from sync code with
a timeout". The naive versions each spawned a fresh thread per
call: when the coroutine blocks its thread synchronously
(a wedged provider, a sync call inside async code), timeout
cancellation cannot interrupt it, the caller returns, and the
orphan thread lives on. Repeated timeouts therefore piled up
threads without bound (measured: 20 blocking timeouts left
19 extra live threads).

Here a process-wide slot semaphore caps concurrent worker
threads. A slot is released by the worker when it actually
exits, so orphans count against the bound; a caller that
cannot get a slot within its own timeout gets a TimeoutError
(unknown/refuse upstream) instead of spawning another thread.
The coroutine runs on a dedicated thread with its own loop,
so this is safe inside or outside a running loop and never
blocks the caller's loop thread on work scheduled into it.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import math
import threading
import time
from typing import Any, Optional

from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

MAX_WORKERS = 8
_slots = threading.BoundedSemaphore(MAX_WORKERS)


def _sanitise_timeout(timeout: Any, default: float) -> float:
    # The default is data too: NaN/inf/bool/negative falls back
    # to a finite budget instead of a NaN deadline.
    try:
        fallback = float(default)
    except (TypeError, ValueError, OverflowError):
        fallback = 45.0
    if isinstance(default, bool) or not math.isfinite(fallback) \
            or fallback <= 0:
        fallback = 45.0
    fallback = min(fallback, 3600.0)
    if isinstance(timeout, bool):
        return fallback
    try:
        value = float(timeout)
    except (TypeError, ValueError, OverflowError):
        return fallback
    if not math.isfinite(value) or value <= 0:
        return fallback
    return min(value, 3600.0)


def run_async_bounded(coro_or_factory: Any, *,
                      timeout: float = 45.0,
                      default_timeout: float = 45.0) -> Any:
    """Await ``coro_or_factory`` from sync code, bounded.

    A callable is treated as a zero-arg factory returning an
    awaitable, created only inside the worker (so a refused
    slot never creates an un-awaited coroutine). A bare
    coroutine/awaitable is closed if it never starts.
    Raises TimeoutError when the budget (slot wait + run) is
    exhausted; the worker may still be finishing a blocking
    call, but it holds its slot until it exits.
    """
    budget = _sanitise_timeout(timeout, default_timeout)
    deadline = time.monotonic() + budget
    if not _slots.acquire(timeout=budget):
        if not callable(coro_or_factory):
            close = getattr(coro_or_factory, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "coroutine close failed: %s", exc_note(exc))
        raise TimeoutError(
            "async worker budget exhausted "
            f"({MAX_WORKERS} concurrent); refusing instead of "
            "spawning another orphan thread")
    remaining = max(0.0, deadline - time.monotonic())
    loop: Optional[asyncio.AbstractEventLoop] = None
    task: Optional[asyncio.Task] = None
    started = False

    async def _guarded():
        nonlocal task, started
        task = asyncio.current_task()
        started = True
        awaitable = coro_or_factory() \
            if callable(coro_or_factory) else coro_or_factory
        # Recompute against the deadline: a delayed worker
        # start must not run the full precomputed budget
        # after the caller already gave up.
        budget_left = max(0.0, deadline - time.monotonic())
        return await asyncio.wait_for(
            awaitable, timeout=min(remaining, budget_left))

    def _worker():
        nonlocal loop
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(_guarded())
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "asyncgen shutdown failed: %s", exc_note(exc))
            try:
                loop.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("loop close failed: %s", exc_note(exc))
            _slots.release()

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(_worker)
    except BaseException:
        _slots.release()
        if not callable(coro_or_factory):
            close = getattr(coro_or_factory, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "coroutine close failed: %s", exc_note(exc))
        raise
    try:
        return future.result(
            timeout=max(0.0, deadline - time.monotonic()))
    except (concurrent.futures.TimeoutError, TimeoutError):
        if future.done() and not future.cancelled():
            # The coroutine itself raised TimeoutError: that is
            # its real failure, not our budget expiring.
            raise
        if loop is not None and task is not None \
                and not task.done():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError as exc:
                logger.debug(
                    "task cancel failed: %s", exc_note(exc))
        raise TimeoutError(
            f"async call exceeded {budget:g}s budget") from None
    except BaseException:
        # Caller interrupted (KeyboardInterrupt/SystemExit):
        # cancel the worker task instead of leaving a
        # consequential coroutine running unattended.
        if loop is not None and task is not None \
                and not task.done():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError as exc:
                logger.debug(
                    "task cancel failed: %s", exc_note(exc))
        if not started and not callable(coro_or_factory):
            close = getattr(coro_or_factory, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "coroutine close failed: %s", exc_note(exc))
        raise
    finally:
        # Never wait: shutdown(wait=True) would re-block past
        # the timeout and make the bound meaningless.
        pool.shutdown(wait=False)

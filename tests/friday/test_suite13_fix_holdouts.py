"""Suite13 fix holdouts (2026-12-28).

Suite13 at 52e014be: 4 failed / 65,994 passed.
- blind13 pin drift: suite10 prefh_ decode blind handler;
  narrowed to ValueError instead of pinning.
- gui lock cancelled waiter leaked when the loop closed
  before the done-callback release ran.
- m25 property 3 flaky from hypothesis tmp_path sharing
  (fixed in that file, unique store per example).
- vision fast-path latency wall average under shard load
  (fixed in that file, least-contended batch, same budget).
"""
import asyncio

from friday.brain.agents import _CrossLoopLock
from friday.memory.preference_memory import _decode_key, _encode_key


def test_decode_key_corrupt_forms_return_text():
    assert _decode_key("prefh_zzzz") == "prefh_zzzz"
    assert _decode_key("prefh_abc") == "prefh_abc"  # odd hex
    assert _decode_key("pref_a") == "pref_a"  # bad padding
    assert _decode_key(_encode_key("scoped_pref")) == "scoped_pref"
    assert _decode_key("legacy_raw") == "legacy_raw"


def test_cancelled_waiter_never_leaks_after_loop_close():
    lock = _CrossLoopLock()

    async def scenario():
        async with lock:
            waiter = asyncio.ensure_future(lock.__aenter__())
            await asyncio.sleep(0.05)
            waiter.cancel()
            try:
                await waiter
            except asyncio.CancelledError:
                pass
        # Immediate re-entry, then loop closes right after:
        # the cancelled waiter must not hold the lock.
        async with lock:
            assert lock.locked
    asyncio.run(scenario())
    assert lock.locked is False
    # And it is acquirable on a fresh loop afterwards.
    async def again():
        async with lock:
            assert lock.locked
    asyncio.run(again())
    assert lock.locked is False


def test_cancelled_waiter_does_not_block_next_waiter():
    lock = _CrossLoopLock()
    order = []

    async def scenario():
        async with lock:
            first = asyncio.ensure_future(lock.__aenter__())
            await asyncio.sleep(0.05)
            first.cancel()
            try:
                await first
            except asyncio.CancelledError:
                pass

            async def second():
                async with lock:
                    order.append("second")
            task = asyncio.ensure_future(second())
            await asyncio.sleep(0.05)
        await asyncio.wait_for(task, timeout=5)
    asyncio.run(scenario())
    assert order == ["second"]
    assert lock.locked is False


def test_lock_serialises_concurrent_waiters():
    lock = _CrossLoopLock()
    inside = []
    peak = []

    async def worker(n):
        async with lock:
            inside.append(n)
            peak.append(len(inside))
            await asyncio.sleep(0.01)
            inside.remove(n)

    async def scenario():
        await asyncio.gather(*(worker(i) for i in range(6)))
    asyncio.run(scenario())
    assert peak and max(peak) == 1
    assert lock.locked is False

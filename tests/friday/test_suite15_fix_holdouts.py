"""Suite15 fix holdouts: broadcast parallelism is structural.

Suite15 shard7 failed test_broadcast_hung_clients_do_not_
serialise on elapsed 7.55s vs a 5s bound while the sends
were in fact parallel (2s per-client timeout, timers late
under shard load). These holdouts pin the load-independent
contract with different shapes: all sends in flight at
once, fast clients served while hung sends are pending,
hung clients dropped, and a lone slow client still times
out and is dropped rather than stalling forever.
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace as NS

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")


def _tracker():
    return {"in_flight": 0, "max_in_flight": 0}


def _enter(state):
    state["in_flight"] += 1
    state["max_in_flight"] = max(
        state["max_in_flight"], state["in_flight"])


def test_broadcast_all_sends_in_flight_at_once():
    from friday.api.routes.commands import _broadcast

    state = _tracker()

    class Hung:
        async def send_json(self, message):
            _enter(state)
            try:
                await asyncio.sleep(30)
            finally:
                state["in_flight"] -= 1

    class Fast:
        def __init__(self):
            self.got = []
            self.in_flight_at_delivery = None

        async def send_json(self, message):
            _enter(state)
            try:
                self.in_flight_at_delivery = state["in_flight"]
                self.got.append(message)
            finally:
                state["in_flight"] -= 1

    fasts = [Fast(), Fast()]
    clients = [Hung() for _ in range(3)] + fasts
    ctx = NS(ws_clients=clients)
    asyncio.run(_broadcast(ctx, {"type": "y"}))
    # 3 hung + 1 fast at a time: a fast send completes
    # without yielding, so the two fasts never overlap
    # each other, but each overlaps all hung sends.
    assert state["max_in_flight"] == 4
    for fast in fasts:
        assert fast.in_flight_at_delivery >= 3
        assert fast.got == [{"type": "y"}]
    assert ctx.ws_clients == fasts


def test_broadcast_lone_hung_client_dropped_not_stalled():
    from friday.api.routes.commands import _broadcast

    class Hung:
        async def send_json(self, message):
            await asyncio.sleep(30)

    hung = Hung()
    ctx = NS(ws_clients=[hung])
    # Bounded by the per-client timeout: completes (well
    # under the 30s sleep) and drops the client.
    asyncio.run(asyncio.wait_for(
        _broadcast(ctx, {"type": "z"}), timeout=20))
    assert ctx.ws_clients == []

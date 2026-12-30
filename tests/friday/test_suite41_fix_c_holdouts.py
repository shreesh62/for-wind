"""suite41 fix C holdouts: toast boot/resume flush race.

Shard5 (8 shards on a small VM) failed
test_boot_and_resume_flush_ordered_exactly_once on thread
identity only: the boot flush, trivial while held, drained
before the resume enqueue when the main thread was
descheduled, so the resume flush respawned a worker. The
outcome was already exactly-once in that interleaving --
a load/test race, not a lost/duplicated toast -- but the
identity assertion assumed the boot flush was still in
flight without gating it.

Fix: the original test now gates the boot flush in
flight, and production coalesces burst triggers on one
worker for a bounded idle window after drain (pending
False while idle, wake job claimed synchronously, exit
and clean respawn after the window). These holdouts pin
both interleavings and the idle semantics generally.
Synthetic data only; no PC/voice/sends/secrets.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from tests.friday.test_run42_fix_holdouts import (
    _lane, _panel_double)


def _wait_until(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class _OrderLane:
    def __init__(self, order, gated=()):
        self.order = order
        self.gated = set(gated)
        self.gate = threading.Event()
        self.entered = threading.Event()

    def send(self, title, body="", *, urgent=False):
        if title in self.gated:
            self.entered.set()
            self.gate.wait(timeout=10)
        self.order.append(title)
        return SimpleNamespace(status="submitted")

    def flush_deferred(self):
        self.order.append("flush")
        return []


def test_drained_boot_flush_then_resume_respawns_once(
        tmp_path):
    # Exact suite41 interleaving, deterministic: boot
    # flush drains while still paused (idle window off),
    # resume flush respawns a worker, held toast still
    # surfaces exactly once and pending stays truthful.
    state = {"paused": True}
    calls = []
    lane = _lane(state, calls, tmp_path / "q.json")
    assert lane.send("held one").status == "deferred"
    panel = _panel_double(lane)
    panel._toast_worker_idle_s = 0
    panel._flush_deferred_toasts_async()  # boot, held
    boot_thread = panel._toast_thread
    boot_thread.join(timeout=10)
    assert not boot_thread.is_alive()
    assert panel._toast_pending is False
    assert calls == []
    assert lane.deferred_count == 1
    state["paused"] = False
    panel._flush_deferred_toasts_async()  # resume
    assert panel._toast_thread is not boot_thread
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert calls == ["held one"]
    assert lane.deferred_count == 0
    assert panel._toast_pending is False


def test_ungated_boot_resume_outcome_any_scheduling(
        tmp_path):
    # The original ungated sequence, repeated: whichever
    # way the threads interleave, exactly once. Identity
    # is deliberately not asserted here.
    for i in range(30):
        state = {"paused": True}
        calls = []
        lane = _lane(
            state, calls, tmp_path / f"q{i}.json")
        assert lane.send("held").status == "deferred"
        panel = _panel_double(lane)
        panel._toast_worker_idle_s = 0
        panel._flush_deferred_toasts_async()
        state["paused"] = False
        panel._flush_deferred_toasts_async()
        panel._toast_thread.join(timeout=10)
        assert not panel._toast_thread.is_alive()
        assert calls == ["held"]
        assert lane.deferred_count == 0
        assert panel._toast_pending is False


def test_burst_after_drain_reuses_idle_worker():
    # Job drains, worker idles with pending False, next
    # burst reuses the same thread; the wake job is
    # claimed, so urgent jumps only pending work.
    order = []
    lane = _OrderLane(order, gated={"second"})
    panel = _panel_double(lane)
    panel._toast_worker_idle_s = 30
    panel._send_toast_async("first", "")
    worker = panel._toast_thread
    assert _wait_until(
        lambda: order == ["first"]
        and panel._toast_pending is False
        and worker.is_alive())
    panel._send_toast_async("second", "")
    assert panel._toast_thread is worker
    assert panel._toast_pending is True
    panel._send_toast_async("urgent", "", urgent=True)
    panel._flush_deferred_toasts_async()
    assert panel._toast_thread is worker
    panel._toast_worker_idle_s = 0
    lane.gate.set()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert order == ["first", "second", "urgent", "flush"]
    assert panel._toast_pending is False


def test_urgent_waking_idle_worker_runs_first():
    order = []
    lane = _OrderLane(order, gated={"urgent"})
    panel = _panel_double(lane)
    panel._toast_worker_idle_s = 30
    panel._send_toast_async("first", "")
    worker = panel._toast_thread
    assert _wait_until(
        lambda: order == ["first"]
        and panel._toast_pending is False
        and worker.is_alive())
    panel._send_toast_async("urgent", "", urgent=True)
    panel._send_toast_async("normal", "")
    panel._flush_deferred_toasts_async()
    assert panel._toast_thread is worker
    panel._toast_worker_idle_s = 0
    lane.gate.set()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert order == ["first", "urgent", "normal", "flush"]
    assert panel._toast_pending is False


def test_repeated_bursts_coalesce_until_window_ends():
    order = []
    lane = _OrderLane(order)
    panel = _panel_double(lane)
    panel._toast_worker_idle_s = 30
    panel._send_toast_async("n0", "")
    worker = panel._toast_thread
    for i in range(1, 6):
        assert _wait_until(
            lambda i=i: order == [
                f"n{j}" for j in range(i)]
            and panel._toast_pending is False
            and worker.is_alive())
        panel._send_toast_async(f"n{i}", "")
        assert panel._toast_thread is worker
    panel._toast_worker_idle_s = 0
    panel._flush_deferred_toasts_async()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert order == [f"n{i}" for i in range(6)] + ["flush"]
    assert panel._toast_pending is False
    # After the window, a later enqueue respawns cleanly.
    panel._send_toast_async("later", "")
    assert panel._toast_thread is not worker
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert order[-1] == "later"
    assert panel._toast_pending is False


def test_idle_worker_exits_after_window():
    order = []
    panel = _panel_double(_OrderLane(order))
    panel._toast_worker_idle_s = 0.2
    panel._send_toast_async("one", "")
    worker = panel._toast_thread
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert order == ["one"]
    assert panel._toast_pending is False


def test_corrupt_idle_window_falls_back_and_drains():
    # A corrupt window must neither hang the worker nor
    # strand queued work: bounded default, clean exit.
    for bad in ("forever", float("nan"), 999):
        order = []
        panel = _panel_double(_OrderLane(order))
        panel._toast_worker_idle_s = bad
        panel._send_toast_async("one", "")
        panel._toast_thread.join(timeout=10)
        assert not panel._toast_thread.is_alive()
        assert order == ["one"]
        assert panel._toast_pending is False

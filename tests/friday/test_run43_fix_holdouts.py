"""run43 fix holdouts: urgent toast jumped the first job.

Windows run43 (candidate 8a52d3ab) failed exactly one
test: test_urgent_jumps_pending_queue_not_running_job
got ['urgent', 'first', 'normal', 'flush']. The worker
thread had not been scheduled yet when the urgent job
was enqueued, so 'first' was still sitting in the
pending list and the urgent head-insert jumped it,
even though 'first' was the job that woke the worker.
Reproduced deterministically by delaying thread start.

Fix: the job that wakes an idle worker is claimed
synchronously at spawn (passed to the worker, out of
the pending list before enqueue returns), urgent jobs
keep call order among themselves, and a claimed job
whose spawn failed stays claimed so the retry runs it
ahead of anything queued since. Synthetic data only;
no PC/voice/sends/secrets.
"""
from __future__ import annotations

from types import SimpleNamespace

import friday.api.routes.panel as panel_mod
from friday.api.routes.panel import PanelState


class _Lane:
    def __init__(self, order):
        self.order = order

    def send(self, title, body="", *, urgent=False):
        self.order.append(title)
        return SimpleNamespace(status="submitted")

    def flush_deferred(self):
        self.order.append("flush")
        return []


class _FakeThread:
    """Thread whose start() never runs the target: the
    test runs it explicitly, modelling a worker thread
    the OS has not scheduled yet."""

    instances = []
    fail_starts = 0

    def __init__(self, target=None, args=(), name=None,
                 daemon=None):
        self.target = target
        self.args = args
        self.started = False
        _FakeThread.instances.append(self)

    def start(self):
        if _FakeThread.fail_starts > 0:
            _FakeThread.fail_starts -= 1
            raise RuntimeError("cannot start new thread")
        self.started = True

    def run(self):
        self.target(*self.args)

    def is_alive(self):
        return False

    def join(self, timeout=None):
        return None


def _panel(monkeypatch, order, fail_starts=0):
    _FakeThread.instances = []
    _FakeThread.fail_starts = fail_starts
    monkeypatch.setattr(panel_mod.threading, "Thread",
                        _FakeThread)
    panel = PanelState.__new__(PanelState)
    panel.toast_lane = _Lane(order)
    panel._toast_pending = False
    return panel


def test_urgent_cannot_jump_job_that_woke_worker(
        monkeypatch):
    # Exact run43 sequence with the worker thread not
    # yet scheduled when urgent is enqueued.
    order = []
    panel = _panel(monkeypatch, order)
    panel._send_toast_async("first", "")
    panel._send_toast_async("normal", "")
    panel._flush_deferred_toasts_async()
    panel._send_toast_async("urgent", "", urgent=True)
    assert panel._toast_pending is True
    assert len(_FakeThread.instances) == 1
    _FakeThread.instances[0].run()
    assert order == ["first", "urgent", "normal", "flush"]
    assert panel._toast_pending is False


def test_urgent_jobs_keep_call_order(monkeypatch):
    order = []
    panel = _panel(monkeypatch, order)
    panel._send_toast_async("first", "")
    panel._send_toast_async("normal", "")
    panel._send_toast_async("urgent one", "", urgent=True)
    panel._flush_deferred_toasts_async()
    panel._send_toast_async("urgent two", "", urgent=True)
    _FakeThread.instances[0].run()
    assert order == ["first", "urgent one", "urgent two",
                     "normal", "flush"]


def test_claimed_job_survives_spawn_failure(monkeypatch):
    # Spawn fails twice; urgent and normal queue behind
    # the claimed first job meanwhile. The successful
    # retry must still run first, then urgent, then
    # normal: a failed spawn does not demote the claimed
    # job back into the pending queue.
    order = []
    panel = _panel(monkeypatch, order, fail_starts=2)
    panel._send_toast_async("first", "")
    assert panel._toast_pending is True
    panel._send_toast_async("urgent", "", urgent=True)
    assert panel._toast_pending is True
    panel._send_toast_async("normal", "")
    assert len(_FakeThread.instances) == 3
    _FakeThread.instances[2].run()
    assert order == ["first", "urgent", "normal"]
    assert panel._toast_pending is False


def test_urgent_waking_idle_worker_runs_first(monkeypatch):
    order = []
    panel = _panel(monkeypatch, order)
    panel._send_toast_async("urgent", "", urgent=True)
    panel._send_toast_async("normal", "")
    panel._flush_deferred_toasts_async()
    _FakeThread.instances[0].run()
    assert order == ["urgent", "normal", "flush"]
    assert panel._toast_pending is False

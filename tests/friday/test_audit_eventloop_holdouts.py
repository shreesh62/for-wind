"""Audit P1 holdouts: blocking sync routes must not stall the
event loop (kill/health stay responsive), task threads are
bounded, and the approvals/tasks inbox is pruned.

Unseen shapes: a router key test, an escalation run and a memory
import that each block for over a second, with health + kill
issued while they are in flight.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import time

import httpx
import pytest

from friday.api.app import create_friday_api
from friday.api.routes.panel import Approval, PanelState, PanelTask
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore,
)

HEADERS = {"X-API-Key": "k"}


@pytest.fixture()
def panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="balanced")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def _client(panel):
    app = create_friday_api(api_key="k", panel=panel)
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport,
                             base_url="http://test",
                             headers=HEADERS, timeout=30.0)


def test_no_blocking_async_panel_handlers(panel):
    """Structural guard: sync-work handlers are plain def
    (threadpool). Only trivial/offloading handlers may be
    async; a new async handler with a sync body fails here."""
    app = create_friday_api(api_key="k", panel=panel)
    allowed_async = {
        "kill_switch", "kill_reset", "cancel_progress_task",
        "pause_progress_task", "resume_progress_task",
        "progress_stream", "root", "panel_page", "health",
        # explicit run_in_threadpool offloaders:
        "get_doctor", "submit_command", "run_due_jobs",
        "queue_sync", "queue_create", "onboarding_models",
        "repair_propose", "repair_model_propose",
        "repair_rollback", "router_local", "conversation",
        "execute_command", "search_memory", "recent_memory",
        "router_local_probe",  # run_in_threadpool offloader
        "remember_fact", "get_status", "get_worldstate",
        "websocket_endpoint",
    }
    offenders = []
    for route in app.routes:
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        if inspect.iscoroutinefunction(endpoint) and \
                endpoint.__name__ not in allowed_async:
            offenders.append(endpoint.__name__)
    assert offenders == []


@pytest.mark.parametrize("path,payload,blocker", [
    ("/api/panel/router/providers/nvidia/test", None,
     "router_test"),
    ("/api/panel/escalation/run",
     {"goal": "hard public research question",
      "sensitivity": "public"}, "escalation"),
    ("/api/panel/memory-import/import",
     {"content_text": "hello world", "filename": "x.txt",
      "consent": True}, "import"),
])
def test_kill_and_health_responsive_during_blocked_route(
        panel, path, payload, blocker):
    started = threading.Event()
    release = threading.Event()

    def block(*args, **kwargs):
        started.set()
        release.wait(timeout=10)
        return {"status": "ok", "imported": 0}

    if blocker == "router_test":
        panel.router_service.test_key = block
    elif blocker == "escalation":
        class _Outcome:
            def to_dict(self):
                return {"status": "ok"}
        panel.escalator.run = lambda *a, **k: (block(), _Outcome())[1]
    else:
        panel.memory_import.import_bytes = block

    async def scenario():
        async with _client(panel) as client:
            blocked = asyncio.create_task(
                client.post(path, json=payload)
                if payload is not None else client.post(path))
            assert await asyncio.to_thread(started.wait, 5)
            t0 = time.monotonic()
            health = await client.get("/api/health")
            kill = await client.post("/api/panel/kill")
            elapsed = time.monotonic() - t0
            assert health.status_code == 200
            assert kill.status_code == 200
            assert kill.json()["killed"] is True
            assert panel.kill.tripped
            # Both answered while the route was still blocked.
            assert not blocked.done()
            assert elapsed < 2.0
            release.set()
            done = await blocked
            assert done.status_code == 200

    asyncio.run(scenario())


def test_inbox_pruning_keeps_active_and_pending(panel):
    for i in range(250):
        task = PanelTask(f"t{i}", f"goal {i}", status="done")
        task.created_at = 1000.0 + i
        panel.tasks[task.id] = task
    for i in range(5):
        task = PanelTask(f"run{i}", "active", status="running")
        task.created_at = 10.0 + i  # old but active: never pruned
        panel.tasks[task.id] = task
    for i in range(250):
        approval = Approval(f"a{i}", "browser", "act",
                            status="denied")
        approval.created_at = 1000.0 + i
        panel.approvals[approval.id] = approval
    for i in range(3):
        approval = Approval(f"pend{i}", "browser", "act",
                            status="pending")
        approval.created_at = 10.0 + i
        panel.approvals[approval.id] = approval
    panel.persist_inbox()
    assert len(panel.tasks) == 205
    assert "t249" in panel.tasks and "t0" not in panel.tasks
    assert all(f"run{i}" in panel.tasks for i in range(5))
    assert len(panel.approvals) == 203
    assert "a249" in panel.approvals and "a0" not in panel.approvals
    assert all(f"pend{i}" in panel.approvals for i in range(3))


def test_task_execution_threads_bounded(panel):
    from friday.api.routes.panel import _execute_task
    panel.operator = object()  # non-None: agents path
    lock = threading.Lock()
    state = {"current": 0, "peak": 0, "done": 0}

    async def fake_run_goal(goal, task_id="", on_waiting=None):
        assert callable(on_waiting)
        with lock:
            state["current"] += 1
            state["peak"] = max(state["peak"], state["current"])
        await asyncio.sleep(0.25)
        with lock:
            state["current"] -= 1
            state["done"] += 1
        return {"status": "done", "verified": True,
                "detail": "ok", "state": {}}

    panel.agents.run_goal = fake_run_goal
    tasks = []
    for i in range(10):
        task = PanelTask(f"bt{i}",
                         "frobnicate the wizzle sprocket "
                         f"thoroughly {i}")
        panel.tasks[task.id] = task
        tasks.append(task)
        _execute_task(panel, None, task)
    deadline = time.time() + 15
    # fake_run_goal counts itself done before returning;
    # the executor claims the task status after the await,
    # so waiting on the counter alone races that claim
    # (Windows runner: last task still "running").  Wait
    # for the statuses the assertion actually checks.
    while time.time() < deadline and (
            state["done"] < 10
            or [t.status for t in tasks] != ["done"] * 10):
        time.sleep(0.05)
    assert state["done"] == 10
    assert state["peak"] <= 4
    assert [t.status for t in tasks] == ["done"] * 10

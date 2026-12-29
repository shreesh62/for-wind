"""Audit sleeps13 holdouts: fixed sleeps -> bounded polls.

Fake clocks prove: condition met early returns early (no full
sleep), timeout is typed/honest (never success), cancellation is
honoured, and deadlines are never overslept.
"""
from __future__ import annotations

import asyncio
import sys
import types

import pytest

from friday.polling import async_poll_until, poll_until


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.slept.append(seconds)
        self.now += seconds


def test_poll_met_immediately_no_sleep():
    clock = FakeClock()
    out = poll_until(lambda: (True, "ready"), timeout_s=2.0,
                     interval_s=0.25, clock=clock, sleep=clock.sleep)
    assert out.met and out.value == "ready" and out.attempts == 1
    assert clock.slept == [] and out.elapsed_s == 0.0


def test_poll_met_early_returns_early():
    clock = FakeClock()
    calls = {"n": 0}

    def check():
        calls["n"] += 1
        return calls["n"] >= 3, calls["n"]

    out = poll_until(check, timeout_s=2.0, interval_s=0.25,
                     clock=clock, sleep=clock.sleep)
    assert out.met and out.attempts == 3
    assert out.elapsed_s == pytest.approx(0.5)  # not the full 2.0
    assert sum(clock.slept) == pytest.approx(0.5)


def test_poll_timeout_typed_not_success_last_value_kept():
    clock = FakeClock()
    out = poll_until(lambda: (False, "still loading"), timeout_s=1.0,
                     interval_s=0.3, clock=clock, sleep=clock.sleep)
    assert out.met is False and out.timed_out is True
    assert out.cancelled is False
    assert out.value == "still loading"
    # Never oversleeps the deadline.
    assert clock.now == pytest.approx(1.0)
    assert all(s <= 0.3 for s in clock.slept)


def test_poll_cancellation_honoured():
    clock = FakeClock()
    state = {"cancel": False}

    def sleep(seconds):
        clock.sleep(seconds)
        state["cancel"] = True

    out = poll_until(lambda: (False, None), timeout_s=5.0,
                     interval_s=0.1, clock=clock, sleep=sleep,
                     cancelled=lambda: state["cancel"])
    assert out.cancelled is True and out.met is False
    assert out.timed_out is False
    assert clock.now == pytest.approx(0.1)


def test_poll_noop_sleeper_cannot_busy_spin():
    attempts = {"n": 0}

    def check():
        attempts["n"] += 1
        return False, None

    out = poll_until(check, timeout_s=2.0, interval_s=0.25,
                     clock=lambda: 0.0, sleep=lambda s: None)
    assert out.timed_out is True
    assert attempts["n"] <= 10  # capped, not wall-clock spinning


def test_poll_check_exception_propagates_unknown_not_met():
    def check():
        raise RuntimeError("unreadable")

    with pytest.raises(RuntimeError):
        poll_until(check, timeout_s=1.0, clock=FakeClock(),
                   sleep=lambda s: None)


def test_async_poll_early_timeout_and_task_cancellation():
    clock = FakeClock()
    calls = {"n": 0}

    async def check():
        calls["n"] += 1
        return calls["n"] >= 2, calls["n"]

    async def fake_sleep(seconds):
        clock.sleep(seconds)

    out = asyncio.run(async_poll_until(
        check, timeout_s=2.0, interval_s=0.25,
        clock=clock, sleep=fake_sleep))
    assert out.met and out.elapsed_s == pytest.approx(0.25)

    clock2 = FakeClock()

    async def never():
        return False, "nope"

    async def fake_sleep2(seconds):
        clock2.sleep(seconds)

    out2 = asyncio.run(async_poll_until(
        never, timeout_s=0.5, interval_s=0.2,
        clock=clock2, sleep=fake_sleep2))
    assert out2.timed_out and not out2.met and out2.value == "nope"
    assert clock2.now == pytest.approx(0.5)

    async def cancel_me():
        task = asyncio.ensure_future(async_poll_until(
            never, timeout_s=30.0, interval_s=0.01))
        await asyncio.sleep(0.03)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_me())


# ------------------------------------------------------------------
# Call-site behaviour
# ------------------------------------------------------------------

def test_system_launch_early_failure_not_full_grace(monkeypatch):
    from friday.actions import system as system_mod

    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)

    slept = []
    monkeypatch.setattr(system_mod.time, "sleep",
                        lambda s: slept.append(s))

    class Proc:
        pid = 4242

        def poll(self):
            return 3  # already exited nonzero

    actions = system_mod.SystemActions()
    monkeypatch.setattr(actions, "_spawn", lambda command: Proc())
    result = actions.launch_app("notepad")
    assert not result.is_success
    assert "code 3" in result.error
    assert slept == []  # no fixed 0.5s grace burned


def test_system_launch_still_running_at_deadline_succeeds(monkeypatch):
    from friday.actions import system as system_mod

    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)

    clock = FakeClock()
    monkeypatch.setattr(system_mod.time, "sleep", clock.sleep)
    monkeypatch.setattr(
        "friday.polling.time.monotonic", clock)

    class Proc:
        pid = 4243

        def poll(self):
            return None

    actions = system_mod.SystemActions()
    monkeypatch.setattr(actions, "_spawn", lambda command: Proc())
    result = actions.launch_app("notepad")
    assert result.is_success
    assert clock.now == pytest.approx(0.5)  # same worst case


def _desktop(monkeypatch, texts):
    """DesktopBrowserController with scripted read_text + fake clock."""
    from friday.actions.desktop_browser import DesktopBrowserController

    mod = types.ModuleType("pyautogui")
    mod.hotkey = lambda *a: None
    mod.typewrite = lambda text, interval=0: None
    mod.press = lambda k: None
    mod.click = lambda x, y: None
    mod.scroll = lambda n: None
    mod.getActiveWindow = lambda: None
    monkeypatch.setitem(sys.modules, "pyautogui", mod)
    clock = FakeClock()
    monkeypatch.setattr(
        "friday.actions.desktop_browser.time.sleep", clock.sleep)
    monkeypatch.setattr("friday.polling.time.monotonic", clock)
    controller = DesktopBrowserController()
    controller._started = True
    controller._window = None
    queue = list(texts)
    reads = {"n": 0}

    def read_text(max_chars=4000):
        reads["n"] += 1
        return queue.pop(0) if len(queue) > 1 else queue[0]

    controller.read_text = read_text
    return controller, clock, reads


def test_desktop_navigate_settles_early_when_host_visible(monkeypatch):
    controller, clock, reads = _desktop(
        monkeypatch, ["", "example.com page"])
    result = controller.navigate("https://example.com/x")
    assert result["ok"] is True and result["settled"] is True
    assert result["verified"] is False  # text != landing proof
    assert "settle_error" not in result
    # 0.4 own-tab pacing + 0.2 focus pacing + one 0.25 poll
    # interval, not a fixed multi-second load sleep.
    assert clock.now == pytest.approx(0.85)
    assert reads["n"] == 2


def test_desktop_navigate_timeout_typed_unknown(monkeypatch):
    controller, clock, reads = _desktop(monkeypatch, [""])
    result = controller.navigate("https://example.com/x")
    assert result["ok"] is True  # dispatched, as before
    assert result["settled"] is False
    assert result["settle_error"] == \
        "load not observed within 2.0s: unknown"
    assert result["verified"] is False
    # 0.4 own-tab + 0.2 focus + 2.0 poll timeout exactly.
    assert clock.now == pytest.approx(2.6)


def test_desktop_foreground_known_not_active_refuses(monkeypatch):
    from friday.actions.desktop_browser import DesktopBrowserController

    clock = FakeClock()
    monkeypatch.setattr(
        "friday.actions.desktop_browser.time.sleep", clock.sleep)
    monkeypatch.setattr("friday.polling.time.monotonic", clock)
    controller = DesktopBrowserController()
    controller._started = True
    controller._window = types.SimpleNamespace(
        isMinimized=False, isActive=False, activate=lambda: None)
    assert controller._ensure_foreground() is False
    assert controller._foreground_verified is False
    assert "timed out" in controller.last_error
    assert clock.now == pytest.approx(0.3)


def test_desktop_foreground_active_immediately_no_sleep(monkeypatch):
    from friday.actions.desktop_browser import DesktopBrowserController

    clock = FakeClock()
    monkeypatch.setattr(
        "friday.actions.desktop_browser.time.sleep", clock.sleep)
    monkeypatch.setattr("friday.polling.time.monotonic", clock)
    controller = DesktopBrowserController()
    controller._started = True
    controller._window = types.SimpleNamespace(
        isMinimized=False, isActive=True, activate=lambda: None)
    assert controller._ensure_foreground() is True
    assert controller._foreground_verified is True
    assert clock.slept == []


def test_primitives_navigate_no_fixed_load_sleep(monkeypatch):
    from friday.actions import primitives as prim
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.result import ActionResult
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    from friday.perception.world_state import WorldStateBuilder

    slept = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds):
        slept.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    class Adapter:
        name, priority = "desk", 60

        def can_handle(self, target, ws):
            return True

        def resolve_element(self, target, ws):
            return ResolvedElement(
                text="x", source=PerceptionSource.UIA, priority=60,
                confidence=0.9, clickable=True)

        async def press_key(self, key):
            return ActionResult.success(action="press_key")

        async def type_text(self, text, element):
            return ActionResult.success(action="type_text")

    saved = prim._resolver
    prim._resolver = AdapterResolver([Adapter()])
    try:
        result = asyncio.run(prim.navigate(
            "https://x.example/", WorldStateBuilder().build()))
    finally:
        prim._resolver = saved
    assert result.is_success
    assert result.evidence.raw["landing_measured"] is False
    assert result.evidence.raw["settle_waited"] is False
    assert slept == [0.2, 0.2]  # inter-step pacing only, no 2.0


def test_verification_wall_never_oversleeps_deadline(monkeypatch):
    from friday.capabilities import verification_wall as wall

    clock = FakeClock()
    monkeypatch.setattr(wall.time, "monotonic", clock)
    monkeypatch.setattr(wall.time, "sleep", clock.sleep)
    controller = types.SimpleNamespace(available=True)
    monkeypatch.setattr(wall, "_wall_state", lambda c: True)
    assert wall.wait_for_human_verification(
        controller, timeout=2.5) is False
    assert clock.now == pytest.approx(2.5)  # not 3.0

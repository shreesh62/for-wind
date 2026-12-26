"""Audit poll14 holdouts: polling bounds + adoption sweep.

Unseen variations of the sleeps13 contract: non-finite/huge/
negative bounds, backwards clocks, raising predicates, async
parity, and the converted call sites must never wait unboundedly,
oversleep a deadline, or report a timeout as success.
"""
from __future__ import annotations

import asyncio
import math
import sys
import types

import pytest

from friday.polling import (
    MAX_TIMEOUT_S, async_poll_until, bounded_seconds, poll_until)


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.slept.append(seconds)
        self.now += seconds


# ------------------------------------------------------------------
# polling.py bounds
# ------------------------------------------------------------------

@pytest.mark.parametrize("timeout", [math.inf, 1e308, 99999.0])
def test_poll_huge_timeout_clamped_not_unbounded(timeout):
    clock = FakeClock()
    out = poll_until(lambda: (False, "never"), timeout_s=timeout,
                     interval_s=1000.0, clock=clock,
                     sleep=clock.sleep)
    assert out.timed_out is True and out.met is False
    assert out.clamped is True and out.cancelled is False
    assert clock.now == pytest.approx(MAX_TIMEOUT_S)
    assert sum(clock.slept) == pytest.approx(MAX_TIMEOUT_S)
    assert out.attempts == len(clock.slept) + 1


@pytest.mark.parametrize("timeout", [math.nan, -5.0, -math.inf])
def test_poll_nan_negative_timeout_checks_once_typed(timeout):
    clock = FakeClock()
    out = poll_until(lambda: (False, "seen"), timeout_s=timeout,
                     clock=clock, sleep=clock.sleep)
    assert out.timed_out is True and out.met is False
    assert out.clamped is True
    assert out.attempts == 1 and out.value == "seen"
    assert clock.slept == []
    # Already-met still reports met with a corrupt timeout.
    out2 = poll_until(lambda: (True, 1), timeout_s=timeout,
                      clock=clock, sleep=clock.sleep)
    assert out2.met is True and out2.timed_out is False
    assert out2.attempts == 1 and out2.value == 1


@pytest.mark.parametrize("interval", [math.nan, 0.0, -1.0])
def test_poll_bad_interval_falls_back_no_busy_spin(interval):
    clock = FakeClock()
    out = poll_until(lambda: (False, None), timeout_s=0.12,
                     interval_s=interval, clock=clock,
                     sleep=clock.sleep)
    assert out.timed_out is True and out.clamped is True
    assert out.attempts == 4
    assert clock.now == pytest.approx(0.12)
    assert clock.slept == [0.05, 0.05, pytest.approx(0.02)]


def test_poll_inf_and_oversize_interval_sleeps_at_most_timeout():
    for interval in (math.inf, 60.0):
        clock = FakeClock()
        out = poll_until(lambda: (False, None), timeout_s=0.3,
                         interval_s=interval, clock=clock,
                         sleep=clock.sleep)
        assert out.timed_out is True and out.attempts == 2
        assert out.met is False
        assert clock.slept == [pytest.approx(0.3)]


def test_poll_tiny_interval_clamped_attempts_bounded():
    clock = FakeClock()
    out = poll_until(lambda: (False, None), timeout_s=0.01,
                     interval_s=1e-9, clock=clock,
                     sleep=clock.sleep)
    assert out.timed_out is True and out.clamped is True
    assert out.attempts == 11
    assert len(clock.slept) == 10
    assert clock.now == pytest.approx(0.01)


def test_poll_backwards_clock_cannot_extend_wait():
    readings = iter([100.0, 90.0, 80.0, 70.0, 60.0, 50.0, 40.0,
                     30.0, 20.0, 10.0])
    slept = []
    out = poll_until(lambda: (False, None), timeout_s=1.0,
                     interval_s=0.25, clock=lambda: next(readings),
                     sleep=slept.append)
    assert out.timed_out is True and out.met is False
    assert out.elapsed_s == 0.0  # never negative
    assert out.attempts == 5
    assert slept == [0.25, 0.25, 0.25, 0.25]
    assert sum(slept) == 1.0  # cap-bounded, not deadline+drift


@pytest.mark.parametrize("bad_clock", [lambda: math.nan,
                                       lambda: math.inf,
                                       lambda: True,
                                       lambda: "now"])
def test_poll_broken_clock_typed_error(bad_clock):
    with pytest.raises(ValueError, match="clock"):
        poll_until(lambda: (True, None), timeout_s=1.0,
                   clock=bad_clock, sleep=lambda s: None)


def test_poll_cancelled_and_check_raising_propagate():
    clock = FakeClock()
    out = poll_until(lambda: (True, None), timeout_s=1.0,
                     clock=clock, sleep=clock.sleep,
                     cancelled=lambda: True)
    assert out.cancelled is True and out.attempts == 0
    assert out.met is False and out.timed_out is False

    def bad_cancel():
        raise RuntimeError("cancel state unknown")

    with pytest.raises(RuntimeError, match="cancel state unknown"):
        poll_until(lambda: (True, None), timeout_s=1.0,
                   clock=clock, sleep=clock.sleep,
                   cancelled=bad_cancel)

    def bad_sleep(seconds):
        raise OSError("sleeper died")

    with pytest.raises(OSError, match="sleeper died"):
        poll_until(lambda: (False, None), timeout_s=1.0,
                   clock=clock, sleep=bad_sleep)


def test_poll_default_sleeper_is_sync_not_asyncio():
    # Regression pin for the duplicated assignment lines: the
    # sync twin must never end up with asyncio.sleep (which
    # would return an un-awaited coroutine and never wait).
    out = poll_until(lambda: (False, None), timeout_s=0.02,
                     interval_s=0.01)
    assert out.timed_out is True and out.met is False
    assert 0.015 <= out.elapsed_s < 5.0
    assert out.attempts >= 2


class UndershootClock:
    """Sleeper that returns early, like Windows timer-tick
    rounding: every nap advances the clock by nap minus a
    fixed tick loss (a sub-tick nap advances it not at all).
    Windows run4: poll timed out at elapsed 0.015 of a 0.02
    timeout and a 0.2s settle at 0.188, because the nominal
    sleep budget was spent before the wall deadline."""

    def __init__(self, tick_loss=0.006):
        self.now = 0.0
        self.tick_loss = tick_loss
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.slept.append(seconds)
        self.now += max(0.0, seconds - self.tick_loss)


def test_poll_undershooting_sleeper_waits_for_deadline():
    clock = UndershootClock()
    out = poll_until(lambda: (False, None), timeout_s=0.02,
                     interval_s=0.01, clock=clock,
                     sleep=clock.sleep)
    assert out.timed_out is True and out.met is False
    # The full timeout actually elapses (top-up naps), instead
    # of timing out early on the spent nominal budget, and
    # the extra attempts stay bounded.
    assert out.elapsed_s >= 0.02
    assert clock.now >= 0.02
    assert out.attempts <= 12

    # A condition met in the final stretch the old code
    # skipped is observed, not reported as a timeout.
    clock2 = UndershootClock()
    out2 = poll_until(lambda: (clock2.now >= 0.019, "late"),
                      timeout_s=0.02, interval_s=0.01,
                      clock=clock2, sleep=clock2.sleep)
    assert out2.met is True and out2.timed_out is False
    assert out2.value == "late"

    # Settle shape from the signin failure: 0.2s deadline,
    # 0.05 interval, coarser tick loss.
    clock3 = UndershootClock(tick_loss=0.012)
    out3 = poll_until(lambda: (False, None), timeout_s=0.2,
                      interval_s=0.05, clock=clock3,
                      sleep=clock3.sleep)
    assert out3.timed_out is True and out3.elapsed_s >= 0.2
    assert out3.attempts <= 14


def test_async_poll_undershooting_sleeper_waits_for_deadline():
    clock = UndershootClock()

    async def never():
        return False, None

    async def fake_sleep(seconds):
        clock.sleep(seconds)

    out = asyncio.run(async_poll_until(
        never, timeout_s=0.02, interval_s=0.01,
        clock=clock, sleep=fake_sleep))
    assert out.timed_out is True and out.met is False
    assert out.elapsed_s >= 0.02
    assert out.attempts <= 12


def test_async_poll_parity_bounds_and_raising():
    clock = FakeClock()

    async def never():
        return False, "no"

    async def fake_sleep(seconds):
        clock.sleep(seconds)

    out = asyncio.run(async_poll_until(
        never, timeout_s=math.nan, clock=clock, sleep=fake_sleep))
    assert out.timed_out is True and out.clamped is True
    assert out.attempts == 1 and out.value == "no"

    clock2 = FakeClock()

    async def fake_sleep2(seconds):
        clock2.sleep(seconds)

    out2 = asyncio.run(async_poll_until(
        never, timeout_s=math.inf, interval_s=1000.0,
        clock=clock2, sleep=fake_sleep2))
    assert out2.timed_out is True and out2.clamped is True
    assert out2.met is False
    assert clock2.now == pytest.approx(MAX_TIMEOUT_S)

    async def boom():
        raise RuntimeError("unreadable")

    with pytest.raises(RuntimeError, match="unreadable"):
        asyncio.run(async_poll_until(
            boom, timeout_s=1.0, clock=FakeClock(),
            sleep=fake_sleep))

    out3 = asyncio.run(async_poll_until(
        never, timeout_s=1.0, clock=FakeClock(), sleep=fake_sleep,
        cancelled=lambda: True))
    assert out3.cancelled is True and out3.attempts == 0
    assert out3.met is False


@pytest.mark.parametrize("value,expected", [
    ("inf", 60.0), (math.inf, 60.0), ("nan", 2.0),
    ("Wed, 21 Oct 2015 07:28:00 GMT", 2.0), (-5, 0.0),
    ("30", 30.0), (None, 2.0), (True, 2.0), (9999, 60.0),
])
def test_bounded_seconds_server_header_shapes(value, expected):
    assert bounded_seconds(value, default=2.0,
                           maximum=60.0) == expected


# ------------------------------------------------------------------
# Converted call sites
# ------------------------------------------------------------------


def test_voice_wait_idle_bounded_on_injected_clock(monkeypatch):
    from friday.voice.streaming import InterruptibleSpeaker

    clock = FakeClock()
    speaker = InterruptibleSpeaker(
        lambda text: b"", lambda audio, stop: None, clock=clock)
    speaker._pending.append("hello")
    monkeypatch.setattr("friday.voice.streaming.time.sleep",
                        clock.sleep)
    assert speaker.wait_idle(timeout=0.02) is False
    assert clock.now == pytest.approx(0.02)  # no 0.005 overshoot
    speaker._pending.clear()
    assert speaker.wait_idle(timeout=math.inf) is True
    assert speaker.wait_idle(timeout=math.nan) is True


def test_verification_wall_inf_timeout_clamped_poll(monkeypatch):
    from friday.capabilities import verification_wall as wall

    clock = FakeClock()
    monkeypatch.setattr(wall.time, "monotonic", clock)
    monkeypatch.setattr(wall.time, "sleep", clock.sleep)
    states = iter([True, True, False])
    monkeypatch.setattr(wall, "_wall_state",
                        lambda c: next(states))
    controller = types.SimpleNamespace(available=True)
    assert wall.wait_for_human_verification(
        controller, timeout=math.inf) is True
    assert clock.slept == [1.0]


def test_atomic_replace_no_overshoot_inf_timeout(tmp_path,
                                                 monkeypatch):
    from friday import atomic_io

    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("new", encoding="utf-8")
    slept = []
    real_sleep = atomic_io._sleep
    monkeypatch.setattr(
        atomic_io, "_sleep",
        lambda s: (slept.append(s), real_sleep(s)))

    def transient(a, b):
        err = OSError("sharing violation")
        err.winerror = 5
        raise err

    monkeypatch.setattr(atomic_io, "_os_replace", transient)
    with pytest.raises(OSError, match="sharing violation"):
        atomic_io.replace_atomic(src, dst, timeout_s=0.03)
    assert slept and sum(slept) <= 0.04  # deadline respected
    assert all(s > 0 for s in slept)

    # Infinite timeout still succeeds once the hold clears.
    attempts = {"n": 0}
    real_replace = atomic_io.os.replace

    def flaky(a, b):
        attempts["n"] += 1
        if attempts["n"] == 1:
            err = OSError("sharing violation")
            err.winerror = 32
            raise err
        return real_replace(a, b)

    monkeypatch.setattr(atomic_io, "_os_replace", flaky)
    atomic_io.replace_atomic(src, dst, timeout_s=math.inf)
    assert dst.read_text(encoding="utf-8") == "new"


def test_motor_wait_and_checked_sleep_refuse_nonfinite():
    from friday.motor.capcut import CapCutSurfaceAdapter
    from friday.motor.executor import MotorExecutor
    from friday.motor.paint import PaintSurfaceAdapter

    for adapter in (PaintSurfaceAdapter(), CapCutSurfaceAdapter()):
        for bad in (math.inf, math.nan, -1.0, True):
            with pytest.raises(ValueError, match="wait|seconds|finite|duration"):
                adapter.wait(bad)
        adapter.wait(0)

    backend = types.SimpleNamespace(
        key=lambda k: None, type_text=lambda t: None)
    executor = MotorExecutor(backend, sleeper=lambda s: None)
    with pytest.raises(ValueError, match="sleep|finite|seconds"):
        executor._sleep_checked(math.inf)
    with pytest.raises(ValueError, match="wait|finite|deadline|seconds"):
        executor._wait_until(math.nan)


def test_system_launch_poll_outcome_in_evidence(monkeypatch):
    from friday.actions import system as system_mod

    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    clock = FakeClock()
    monkeypatch.setattr(system_mod.time, "sleep", clock.sleep)
    monkeypatch.setattr("friday.polling.time.monotonic", clock)

    class Running:
        pid = 5151

        def poll(self):
            return None

    actions = system_mod.SystemActions()
    monkeypatch.setattr(actions, "_spawn", lambda command: Running())
    result = actions.launch_app("notepad")
    assert result.is_success is True
    raw = result.evidence.raw
    assert raw["still_running_at_deadline"] is True
    assert raw["exit_observed"] is False
    assert raw["exit_code"] is None

    class Exited:
        pid = 5152

        def poll(self):
            return 0

    monkeypatch.setattr(actions, "_spawn", lambda command: Exited())
    result2 = actions.launch_app("notepad")
    raw2 = result2.evidence.raw
    assert raw2["exit_observed"] is True
    assert raw2["still_running_at_deadline"] is False
    assert raw2["exit_code"] == 0


def test_desktop_fill_settle_timeout_and_empty_unverified(
        monkeypatch):
    from friday.actions.desktop_browser import (
        DesktopBrowserController)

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
    controller.read_text = lambda max_chars=4000: "some page text"
    els = [{"index": 0, "x": 10, "y": 10, "text": "field"}]

    result = controller.fill_index(0, "query", els)
    assert result["verified"] is False
    assert result["settle_timed_out"] is True

    result2 = controller.fill_index(0, "", els)
    # Page text cannot prove the field cleared: not verified.
    assert result2["verified"] is False
    assert result2["perception_error"] == (
        "foreground unverified: no window captured; "
        "fill unverified: cleared state not observable "
        "in page text")
    # ok = action performed; verified is the honest verdict and
    # consumers (browser adapter) require verified is True.
    assert result2["ok"] is True
    assert result2["verified"] is False
    assert result2["partial"] is True


def test_core_settle_timeout_rides_metadata():
    from friday.actions.result import ActionStatus
    from friday.core import EngineConfig, FridayEngine
    from friday.perception.types import WindowInfo
    from friday.perception.world_state import WorldStateBuilder

    builder = WorldStateBuilder()
    builder.set_window_info(
        WindowInfo(title="App", process_name="app.exe", pid=1))
    builder.set_screenshot_hash("same")
    state = builder.build()
    engine = FridayEngine(
        config=EngineConfig(allow_unverified_success=False))
    engine.perceive = lambda: state
    result = engine.execute_verified(
        action_fn=lambda: "done", action_type="click",
        target="button")
    assert result.status == ActionStatus.NEEDS_REPAIR
    assert result.metadata["settle_timed_out"] is True



"""Audit dom15 holdouts: stability primitive + converted sites.

Unseen variations of the DOM/discovery settle contract: a
signature must be identical for N consecutive accepted samples
before it counts as settled; flapping, raising, invalid or
rejected samples reset the run; timeout/cancel are typed and
never read as stable; only a hash of the signature is kept.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import types

import pytest

from friday.stability import StabilityStatus, signature_hash, wait_for_stable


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


def _seq(values):
    queue = list(values)
    return lambda: queue.pop(0) if len(queue) > 1 else queue[0]


# ------------------------------------------------------------------
# Core semantics
# ------------------------------------------------------------------

def test_stabilises_after_changes():
    clock = FakeClock()
    out = wait_for_stable(
        _seq(["loading", "spinner", "final", "final", "final"]),
        timeout_s=5.0, interval_s=0.1, stable_samples=3,
        clock=clock, sleep=clock.sleep)
    assert out.stable and out.status is StabilityStatus.STABLE
    assert out.samples == 5 and out.consecutive == 3
    assert out.elapsed_s == pytest.approx(0.4)
    assert out.last_signature_hash == signature_hash("final")
    assert out.last_error is None and out.signature_errors == 0
    assert "final" not in repr(out)  # hash only, never page text


def test_already_stable_samples_immediately():
    clock = FakeClock()
    out = wait_for_stable(
        lambda: ("url", 42), timeout_s=5.0, interval_s=0.1,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.stable and out.samples == 2
    assert clock.slept == [pytest.approx(0.1)]


def test_flaps_forever_times_out_typed():
    clock = FakeClock()
    flip = {"n": 0}

    def signature():
        flip["n"] += 1
        return "even" if flip["n"] % 2 else "odd"

    out = wait_for_stable(
        signature, timeout_s=0.5, interval_s=0.1,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.timed_out and not out.stable
    assert out.status is StabilityStatus.TIMED_OUT
    assert out.consecutive == 1
    assert clock.now == pytest.approx(0.5)  # bounded deadline
    assert out.last_signature_hash in (
        signature_hash("even"), signature_hash("odd"))


def test_raises_then_stabilises():
    clock = FakeClock()
    calls = {"n": 0}

    def signature():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("DOM detached")
        return "ready"

    out = wait_for_stable(
        signature, timeout_s=5.0, interval_s=0.1,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.stable and out.samples == 4
    assert out.signature_errors == 2
    assert out.last_error is None  # recovered; count keeps history


def test_raises_forever_typed_error_no_hash_no_secret():
    clock = FakeClock()

    def signature():
        raise RuntimeError("boom token=supersecretvalue123")

    out = wait_for_stable(
        signature, timeout_s=0.3, interval_s=0.1,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.timed_out and not out.stable
    assert out.last_signature_hash is None
    assert out.signature_errors == out.samples >= 3
    assert "RuntimeError" in out.last_error
    assert "supersecretvalue123" not in out.last_error
    assert "supersecretvalue123" not in repr(out)


def test_error_resets_run():
    clock = FakeClock()
    calls = {"n": 0}

    def signature():
        calls["n"] += 1
        if calls["n"] == 3:
            raise ValueError("detached")
        return "same"

    out = wait_for_stable(
        signature, timeout_s=5.0, interval_s=0.1,
        stable_samples=3, clock=clock, sleep=clock.sleep)
    # same, same, error, same, same, same -> stable at sample 6.
    assert out.stable and out.samples == 6


def test_cancelled_typed():
    clock = FakeClock()
    out = wait_for_stable(
        lambda: "x", timeout_s=5.0, interval_s=0.1,
        stable_samples=5, clock=clock, sleep=clock.sleep,
        cancelled=lambda: clock.now >= 0.2)
    assert out.cancelled and not out.stable and not out.timed_out
    assert out.samples == 2  # t=0, 0.1; cancel checked before t=0.2 sample
    assert out.last_signature_hash == signature_hash("x")


def test_accept_gate_rejected_samples_reset_without_error():
    clock = FakeClock()
    out = wait_for_stable(
        _seq(["before", "before", "after", "after"]),
        timeout_s=5.0, interval_s=0.1, stable_samples=2,
        accept=lambda sig: sig != "before",
        clock=clock, sleep=clock.sleep)
    assert out.stable and out.samples == 4
    assert out.signature_errors == 0 and out.last_error is None

    clock2 = FakeClock()
    out2 = wait_for_stable(
        lambda: "before", timeout_s=0.3, interval_s=0.1,
        stable_samples=2, accept=lambda sig: sig != "before",
        clock=clock2, sleep=clock2.sleep)
    # Unchanged-but-stable must not settle early or at all.
    assert out2.timed_out and out2.consecutive == 0
    assert clock2.now == pytest.approx(0.3)


def test_accept_raising_is_not_stable_sample():
    clock = FakeClock()

    def accept(_sig):
        raise KeyError("gate broke")

    out = wait_for_stable(
        lambda: "x", timeout_s=0.2, interval_s=0.1,
        stable_samples=2, accept=accept,
        clock=clock, sleep=clock.sleep)
    assert out.timed_out and out.signature_errors >= 2
    assert "KeyError" in out.last_error


# ------------------------------------------------------------------
# Bounds sanitising
# ------------------------------------------------------------------

@pytest.mark.parametrize("timeout", [math.nan, -1.0, -math.inf])
def test_nan_negative_deadline_checks_once_typed(timeout):
    clock = FakeClock()
    out = wait_for_stable(
        lambda: "x", timeout_s=timeout, interval_s=0.1,
        stable_samples=3, clock=clock, sleep=clock.sleep)
    assert out.timed_out and out.clamped
    assert out.samples == 1 and clock.slept == []


def test_inf_deadline_clamped_not_unbounded():
    clock = FakeClock()
    flip = {"n": 0}

    def signature():
        flip["n"] += 1
        return flip["n"]

    out = wait_for_stable(
        signature, timeout_s=math.inf, interval_s=3600.0,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.timed_out and out.clamped
    assert clock.now == pytest.approx(3600.0)


def test_nan_interval_falls_back_no_busy_spin():
    clock = FakeClock()
    out = wait_for_stable(
        _seq(["a", "b", "a", "b", "a", "b"]),
        timeout_s=0.12, interval_s=math.nan, stable_samples=2,
        clock=clock, sleep=clock.sleep)
    assert out.timed_out and out.clamped
    assert clock.now == pytest.approx(0.12)
    assert all(s <= 0.05 + 1e-9 for s in clock.slept)


def test_stable_samples_sanitised():
    clock = FakeClock()
    out = wait_for_stable(
        lambda: "x", timeout_s=1.0, stable_samples=0,
        clock=clock, sleep=clock.sleep)
    assert out.stable and out.samples == 1 and out.clamped
    assert out.required_samples == 1
    with pytest.raises(TypeError):
        wait_for_stable(lambda: "x", timeout_s=1.0,
                        stable_samples=True)
    with pytest.raises(TypeError):
        wait_for_stable(lambda: "x", timeout_s=1.0,
                        stable_samples=2.0)


# ------------------------------------------------------------------
# Canonical hashing
# ------------------------------------------------------------------

@pytest.mark.parametrize("a,b", [
    (1, "1"), (1, True), (1, 1.0), (0, False), ("a", b"a"),
    (b"a", bytearray(b"a")), ([1, 2], (1, 2)),
    ({1, 2}, frozenset({1, 2})), (None, ""), (None, 0),
    (("a|b", "c"), ("a", "b|c")), (("ab", "c"), ("a", "bc")),
    ({"a": 1}, {"a": "1"}), ((1, 2), (1, "2")),
    ("a:b", "a"), ((2, "x"), (2, "x", "")),
])
def test_identical_but_different_type_or_framing_differs(a, b):
    assert signature_hash(a) != signature_hash(b)


def test_hash_order_insensitive_where_semantics_are():
    assert signature_hash({"a": 1, "b": 2}) == \
        signature_hash({"b": 2, "a": 1})
    assert signature_hash({3, 1, 2}) == signature_hash({2, 3, 1})
    assert signature_hash(-0.0) == signature_hash(0.0)
    assert signature_hash(("x", [1, {"y": (2,)}])) == \
        signature_hash(("x", [1, {"y": (2,)}]))


def test_alternating_types_never_stable():
    clock = FakeClock()
    out = wait_for_stable(
        _seq([1, "1", 1, "1", 1, "1"]), timeout_s=0.5,
        interval_s=0.1, stable_samples=2,
        clock=clock, sleep=clock.sleep)
    assert out.timed_out and out.consecutive == 1


@pytest.mark.parametrize("bad", [
    object(), math.nan, math.inf, ("ok", math.nan),
    {"k": object()}, [object()],
])
def test_invalid_signature_not_stable_typed(bad):
    clock = FakeClock()
    out = wait_for_stable(
        lambda: bad, timeout_s=0.2, interval_s=0.1,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.timed_out and out.signature_errors >= 2
    assert out.last_error  # typed, never empty
    with pytest.raises(ValueError):
        signature_hash(bad)


def test_deeply_nested_and_huge_node_count_invalid():
    deep = current = []
    for _ in range(60):
        nxt = []
        current.append(nxt)
        current = nxt
    with pytest.raises(ValueError):
        signature_hash(deep)
    with pytest.raises(ValueError):
        signature_hash(list(range(200_000)))


def test_huge_signature_bounded_hash_tail_detected():
    marker = "SECRET-PAGE-TEXT-MARKER"
    huge_a = marker + "x" * 2_000_000 + "tail-a"
    huge_b = marker + "x" * 2_000_000 + "tail-b"
    assert signature_hash(huge_a) != signature_hash(huge_b)
    clock = FakeClock()
    out = wait_for_stable(
        lambda: huge_a, timeout_s=5.0, interval_s=0.1,
        stable_samples=2, clock=clock, sleep=clock.sleep)
    assert out.stable
    assert len(out.last_signature_hash) == 64
    assert marker not in repr(out)


# ------------------------------------------------------------------
# Async twin
# ------------------------------------------------------------------


# ------------------------------------------------------------------
# Converted site: desktop click_index/scroll changed-and-stable
# ------------------------------------------------------------------

def _desktop(monkeypatch, texts):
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
    if callable(texts):
        controller.read_text = texts
    else:
        queue = list(texts)
        controller.read_text = lambda max_chars=4000: (
            queue.pop(0) if len(queue) > 1 else queue[0])
    return controller, clock


def test_desktop_click_transient_then_stable_settles(monkeypatch):
    controller, clock = _desktop(
        monkeypatch, ["before", "spinner", "final", "final"])
    res = controller.click_index(
        0, [{"index": 0, "text": "Go", "x": 5, "y": 5}])
    assert res["ok"] is True and res["changed"] is True
    assert res["stable"] is True
    assert res["settle_timed_out"] is False
    assert clock.now == pytest.approx(0.2)  # <= old 0.6 worst case


def test_desktop_click_flapping_change_not_settled(monkeypatch):
    flip = {"n": 0}

    def read_text(max_chars=4000):
        flip["n"] += 1
        if flip["n"] == 1:
            return "before"
        return "state-a" if flip["n"] % 2 else "state-b"

    controller, clock = _desktop(monkeypatch, read_text)
    res = controller.click_index(
        0, [{"index": 0, "text": "Go", "x": 5, "y": 5}])
    assert res["changed"] is True  # change observed...
    assert res["stable"] is False  # ...but never settled
    assert res["settle_timed_out"] is True
    assert clock.now == pytest.approx(0.6)  # same worst case


def test_desktop_scroll_unchanged_not_settled_early(monkeypatch):
    controller, clock = _desktop(monkeypatch, ["same"])
    res = controller.scroll("down")
    assert res["scrolled"] is False
    assert res["stable"] is False
    assert res["settle_timed_out"] is True
    assert clock.now == pytest.approx(0.5)  # full old budget


# ------------------------------------------------------------------
# Converted site: human verify poll (poll_until, same budget)
# ------------------------------------------------------------------

def _operator(pace, verify_results):
    from friday.human.executor import HumanOperator
    op = HumanOperator.__new__(HumanOperator)
    op.pace = pace
    op.kill = types.SimpleNamespace(tripped=False)
    op._control_check = lambda: None
    slept = []
    op._sleep = slept.append
    op.observe_count = 0
    results = list(verify_results)
    op.surface = types.SimpleNamespace(
        observe=lambda: types.SimpleNamespace(text="after"))
    op._verify = lambda step, before, after, output: (
        results.pop(0) if len(results) > 1 else results[0])
    step = types.SimpleNamespace(
        action="click", target="button", text="")
    return op, step, slept


def test_human_verify_poll_early_exit_same_interval():
    op, step, slept = _operator(
        0.1, [(False, "no"), (False, "no"), (True, "yes")])
    after, ok, evidence = op._observe_and_verify(
        step, before=None, output="")
    assert ok is True and evidence == "yes"
    assert op.observe_count == 3
    assert slept == [0.05, 0.05]


def test_human_verify_poll_pace_zero_checks_once():
    op, step, slept = _operator(0.0, [(False, "no")])
    _after, ok, _evidence = op._observe_and_verify(
        step, before=None, output="")
    assert ok is False and op.observe_count == 1 and slept == []


def test_human_verify_poll_noop_sleeper_attempts_bounded():
    op, step, slept = _operator(0.1, [(False, "no")])
    _after, ok, _evidence = op._observe_and_verify(
        step, before=None, output="")
    assert ok is False
    # Budget 0.8s / 0.05 interval: attempt cap, not a busy spin
    # for the whole wall-clock deadline under a no-op sleeper.
    assert op.observe_count <= 18
    assert all(s <= 0.05 for s in slept)


# ------------------------------------------------------------------
# Converted site: kernel suspend wait (poll_until)
# ------------------------------------------------------------------

def _runtime(probe):
    from friday.kernel.execution import GoalExecutionRuntime
    runtime = GoalExecutionRuntime.__new__(GoalExecutionRuntime)
    runtime._kernel = types.SimpleNamespace(
        is_goal_suspended=probe)
    runtime._degraded_reasons = []
    return runtime


def test_kernel_suspend_resumes():
    states = iter([True, True, False])
    runtime = _runtime(lambda goal_id: next(states))
    assert runtime._await_resume("g1", timeout=5.0) is True
    assert runtime._degraded_reasons == []


def test_kernel_suspend_timeout_degrades_typed():
    runtime = _runtime(lambda goal_id: True)
    assert runtime._await_resume("g1", timeout=0.05) is True
    assert any("suspend_wait_timeout" in reason
               for reason in runtime._degraded_reasons)


def test_kernel_suspend_probe_error_and_nan_timeout():
    def boom(goal_id):
        raise RuntimeError("kernel gone")

    runtime = _runtime(boom)
    assert runtime._await_resume("g1", timeout=5.0) is False
    assert any("suspend_check_failed" in reason
               and "RuntimeError" in reason
               for reason in runtime._degraded_reasons)

    runtime2 = _runtime(lambda goal_id: True)
    assert runtime2._await_resume("g1", timeout=math.nan) is True
    assert any("suspend_wait_timeout" in reason
               for reason in runtime2._degraded_reasons)


# ------------------------------------------------------------------
# Converted site: dedicated Chrome CDP poll (poll_until)
# ------------------------------------------------------------------

def _chrome_bridge(monkeypatch, tmp_path, connect):
    import subprocess

    import friday.actions.chrome_launcher as launcher
    import friday.actions.chrome_profiles as profiles
    import friday.human.lanes as lanes
    import friday.human.surfaces as surfaces
    from friday.windows.chrome import ChromeBridge

    clock = FakeClock()
    monkeypatch.setattr("friday.polling.time.monotonic", clock)
    monkeypatch.setattr("friday.polling.time.sleep", clock.sleep)
    # Prod3-d: launch argv[0] must be absolute (a bare
    # chrome.exe resolves through cwd first on Windows) and
    # the child env is scrubbed of provider keys while GUI
    # session locators stay.
    chrome_exe = str(tmp_path / "chrome.exe")
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-" + "A" * 40)
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setattr(
        profiles, "find_chrome_executable", lambda: chrome_exe)
    monkeypatch.setattr(
        profiles, "devtools_active_port", lambda path: None)
    monkeypatch.setattr(launcher, "cdp_reachable", lambda port: False)
    monkeypatch.setattr(
        lanes, "dedicated_chrome_command",
        lambda chrome, profile, explicit_fallback: {
            "status": "ok", "args": [chrome]})
    proc = types.SimpleNamespace(
        pid=4242, returncode=None, terminated=False,
        poll=lambda: None, spawn_args=None, spawn_kwargs=None)
    proc.terminate = lambda: setattr(proc, "terminated", True)
    proc.wait = lambda timeout=None: 0

    def fake_popen(args, **kwargs):
        proc.spawn_args = args
        proc.spawn_kwargs = kwargs
        return proc

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        surfaces.BrowserSurface, "connect_cdp",
        staticmethod(connect))
    return ChromeBridge(profile_dir=tmp_path), clock, proc


def test_chrome_cdp_poll_connects_after_retries(
        monkeypatch, tmp_path):
    calls = {"n": 0}

    def connect(url, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("CDP not up yet")
        return types.SimpleNamespace(name="surface")

    bridge, clock, proc = _chrome_bridge(
        monkeypatch, tmp_path, connect)
    session = bridge.connect_dedicated_profile(
        explicit_fallback=True)
    assert session.connected is True
    assert calls["n"] == 3
    assert clock.slept == [pytest.approx(0.2)] * 2
    assert proc.terminated is False
    assert os.path.isabs(proc.spawn_args[0])
    assert proc.spawn_kwargs["stdin"] is subprocess.DEVNULL
    assert proc.spawn_kwargs["stdout"] is subprocess.DEVNULL
    assert proc.spawn_kwargs["stderr"] is subprocess.DEVNULL
    assert "NVIDIA_API_KEY" not in proc.spawn_kwargs["env"]
    assert proc.spawn_kwargs["env"].get("DISPLAY") == ":99"


def test_chrome_cdp_poll_exhausts_50_typed_no_secret(
        monkeypatch, tmp_path):
    from friday.windows.uia import SurfaceUnavailable
    calls = {"n": 0}

    def connect(url, **kwargs):
        calls["n"] += 1
        raise RuntimeError("refused token=supersecretvalue123")

    bridge, clock, proc = _chrome_bridge(
        monkeypatch, tmp_path, connect)
    with pytest.raises(SurfaceUnavailable) as caught:
        bridge.connect_dedicated_profile(explicit_fallback=True)
    assert calls["n"] == 50  # exact old attempt bound
    assert sum(clock.slept) == pytest.approx(9.8)
    assert proc.terminated is True  # never orphan half-launch
    assert "RuntimeError" in str(caught.value)
    assert "supersecretvalue123" not in str(caught.value)

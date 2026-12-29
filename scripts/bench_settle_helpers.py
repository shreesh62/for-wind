"""VM benchmark for the settle helpers (audit perf16).

No PC, browser or network: fake-clock accounting proves the
deterministic part (attempts / evaluate-or-discovery counts /
total slept vs the old fixed wait, which is the deadline),
and real monotonic timing measures the CPU overhead the
helpers themselves add per sample.  Run from the repo root:

    python3 scripts/bench_settle_helpers.py

Numbers are VM-relative; compare p50 before/after a change
on the same machine, and treat the fake-clock counts (not
the CPU times) as the contract.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from friday.dom_settle import settle_page  # noqa: E402
from friday.motor.settle import (  # noqa: E402
    element_signature, settle_poll)
from friday.polling import poll_until  # noqa: E402
from friday.stability import (  # noqa: E402
    signature_hash, wait_for_stable)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    async def asleep(self, seconds):
        self.sleep(seconds)


_FAILURES = []


def report(label, attempts, clock, ok, old_wait, expected=None):
    print(f"{label:<46} attempts={attempts:<4} "
          f"slept={sum(clock.slept):.3f}s "
          f"(old fixed wait {old_wait:.3f}s) ok={ok}")
    if expected is not None and ok is not expected:
        print(f"  FAIL: expected ok={expected}")
        _FAILURES.append(label)


def fake_clock_cases():
    print("== fake clock: attempts / slept vs old fixed wait ==")
    clock = FakeClock()
    out = poll_until(lambda: (True, 1), timeout_s=2.0,
                     clock=clock, sleep=clock.sleep)
    report("poll already-met", out.attempts, clock,
           out.met, 2.0, expected=True)
    clock = FakeClock()
    out = poll_until(lambda: (False, None), timeout_s=0.8,
                     interval_s=0.1, clock=clock,
                     sleep=clock.sleep)
    report("poll never-met", out.attempts, clock,
           out.met, 0.8, expected=False)
    for timeout in (0.8, 0.2, 0.04, 0.01):
        clock = FakeClock()
        out = wait_for_stable(
            lambda: "x", timeout_s=timeout, interval_s=0.1,
            stable_samples=3, clock=clock, sleep=clock.sleep)
        report(f"stability stable timeout={timeout}",
               out.samples, clock, out.stable, timeout)

    class Page:
        def __init__(self, sigs):
            self.sigs = sigs
            self.calls = 0
            self.url = "https://example.test/"

        async def evaluate(self, script):
            idx = min(self.calls, len(self.sigs) - 1)
            self.calls += 1
            return self.sigs[idx]

    sig = ["https://example.test/", "complete", "T",
           100, 10, 0, 0]
    for timeout in (1.5, 0.8, 0.3, 0.2, 0.04, 0.01):
        page, clock = Page([sig]), FakeClock()
        out = asyncio.run(settle_page(
            page, timeout, clock=clock, sleep=clock.asleep))
        report(f"dom stable timeout={timeout} "
               f"evals={page.calls}",
               out.attempts, clock, out.settled, timeout)
    changing = [[*sig[:3], i, i, 0, 0] for i in range(100)]
    page, clock = Page(changing), FakeClock()
    out = asyncio.run(settle_page(
        page, 0.8, clock=clock, sleep=clock.asleep))
    report(f"dom never-stable evals={page.calls}",
           out.attempts, clock, out.settled, 0.8,
           expected=False)

    def els(names):
        return [SimpleNamespace(
            name=name, role="button",
            bounds=SimpleNamespace(x=i * 10, y=0, w=40, h=40),
            enabled=True, value="")
            for i, name in enumerate(names)]

    baseline = element_signature(els(["Home"]))
    for label, kw, script in (
            ("motor baseline changed+stable",
             dict(baseline_signature=baseline), [els(["Ed"])]),
            ("motor baseline unchanged",
             dict(baseline_signature=baseline),
             [els(["Home"])]),
            ("motor conclusive immediate",
             dict(conclusive=lambda e: True), [els(["M"])]),
            ("motor conclusive+stable",
             dict(conclusive=lambda e: True,
                  require_stable=True), [els(["M"])])):
        clock, calls = FakeClock(), {"i": 0}

        def discover(script=script, calls=calls):
            entry = script[min(calls["i"], len(script) - 1)]
            calls["i"] += 1
            return entry

        out = settle_poll(
            discover, timeout_s=0.4, wait=clock.sleep,
            clock=clock, signature=element_signature, **kw)
        report(f"{label} discoveries={calls['i']}",
               out.attempts, clock, out.met, 0.4)
    # Signature-call accounting: conclusive-only and
    # not-yet-conclusive samples must not pay for a
    # signature that cannot affect the outcome.
    sig_calls = {"i": 0}

    def counting_sig(elements):
        sig_calls["i"] += 1
        return element_signature(elements)

    clock = FakeClock()
    out = settle_poll(
        lambda: els(["M"]), timeout_s=0.4, wait=clock.sleep,
        clock=clock, conclusive=lambda e: False,
        signature=counting_sig)
    print(f"{'motor conclusive-only never':<46} "
          f"attempts={out.attempts:<4} "
          f"signature_calls={sig_calls['i']}")


def cpu(label, fn, reps):
    times = []
    for _ in range(reps):
        start = time.perf_counter()
        fn()
        times.append((time.perf_counter() - start) * 1000)
    times.sort()
    print(f"{label:<46} p50={times[len(times) // 2]:.3f}ms "
          f"p95={times[int(len(times) * 0.95)]:.3f}ms "
          f"reps={reps}")


def cpu_cases():
    print("== CPU overhead per call (real monotonic) ==")
    cpu("poll already-met",
        lambda: poll_until(lambda: (True, 1), timeout_s=2.0),
        2000)
    cpu("stability 3 samples, small signature",
        lambda: wait_for_stable(
            lambda: ("u", 42), timeout_s=0.8, interval_s=0.1,
            stable_samples=3, clock=FakeClock(),
            sleep=lambda s: None),
        2000)
    cpu("signature_hash small tuple",
        lambda: signature_hash(("url", 42, "title", 100)),
        5000)
    cpu("signature_hash 800-char text",
        lambda: signature_hash((False, "x" * 800)), 2000)
    cpu("signature_hash 2M-char str",
        lambda: signature_hash("x" * 2_000_000), 20)
    data = list(range(10_000))
    cpu("signature_hash list 10k ints",
        lambda: signature_hash(data), 50)
    mapping = {str(i): i for i in range(10_000)}
    cpu("signature_hash dict 10k",
        lambda: signature_hash(mapping), 20)
    names = [f"el{i}" for i in range(1000)]
    cpu("signature_hash list 1k str",
        lambda: signature_hash(names), 200)
    for count in (100, 500, 2000, 10_000):
        elements = [SimpleNamespace(
            name=f"Element {i}", role="button",
            bounds=SimpleNamespace(x=i * 10.123, y=0, w=40,
                                   h=40),
            enabled=True, value="") for i in range(count)]
        cpu(f"element_signature n={count}",
            lambda elements=elements:
            element_signature(elements),
            100 if count <= 500 else 20)


def main() -> int:
    fake_clock_cases()
    cpu_cases()
    if _FAILURES:
        print(f"FAIL: {len(_FAILURES)} expected outcome(s) missed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

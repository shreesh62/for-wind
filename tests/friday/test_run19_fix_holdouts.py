"""Run19 holdouts: find_exact speed + blind13 inventory drift.

Windows run19 failed two shards: benchmark find_exact p95
10.156ms over its 5ms target, and test_legit_remainder_pinned
(preference_memory gained a blind except in suite10).

Shape pins, not wall clock: a repeated find on one snapshot
must not re-norm every element, and the benchmark CPU clock
must not charge sibling-thread CPU to the measured stage.
"""
from __future__ import annotations

import threading
import time

from friday.benchmarks import speed as bench
from friday.human import perception
from friday.human.perception import Element, Observation
from friday.memory.preference_memory import _decode_key, _encode_key


def _obs(n=300):
    return Observation(surface="fake", title="Inbox", elements=[
        Element(ref=f"e{i}",
                role="button" if i % 3 else "link",
                name=f"Item {i}" if i else "Compose",
                text=f"Item {i}",
                bounds=(i, i, 80, 24), enabled=True,
                attrs={"selector": f"#item-{i}"})
        for i in range(n)])


def test_repeated_find_does_not_renorm_snapshot(monkeypatch):
    obs = _obs()
    # The benchmark shape: exact name, wrong role -> miss.
    assert obs.find("Compose", role="button") is None
    calls = []
    real = perception._norm

    def counting(text):
        calls.append(text)
        return real(text)

    monkeypatch.setattr(perception, "_norm", counting)
    assert obs.find("Compose", role="button") is None
    assert obs.find("Item 12").label == "Item 12"
    assert obs.find("nonexistent thing") is None
    # Queries only: label/text norms are cached per snapshot.
    assert len(calls) <= 3


def test_norm_cache_recomputes_when_elements_replaced():
    obs = _obs(3)
    assert obs.find("Item 1").label == "Item 1"
    object.__setattr__(obs, "elements", (
        Element(ref="x", role="button", name="Send",
                bounds=(0, 0, 10, 10), enabled=True),))
    assert obs.find("Send").label == "Send"
    assert obs.find("Item 1") is None


def test_find_equivalence_after_cache():
    obs = Observation(surface="fake", title="T", elements=[
        Element(ref="a", role="button", name="Save",
                bounds=(0, 0, 10, 10), enabled=False),
        Element(ref="b", role="button", name="Save as",
                bounds=(0, 20, 10, 10), enabled=True),
        Element(ref="c", role="link", name="Compose",
                bounds=(0, 40, 10, 10), enabled=True)])
    assert obs.find("Compose", role="button") is None
    assert obs.find("Compose").label == "Compose"
    try:
        obs.find("Save")
    except LookupError:
        pass
    else:  # disabled exact must refuse its neighbour
        raise AssertionError("disabled exact neighbour accepted")
    assert obs.contains("compose") is True
    assert obs.candidates("compose")[0]["label"] == "Compose"


def test_bench_cpu_clock_ignores_sibling_thread():
    stop = threading.Event()

    def burn():
        while not stop.is_set():
            pass

    worker = threading.Thread(target=burn, daemon=True)
    worker.start()
    try:
        samples = bench._timeit(
            lambda: None, 8, clock=time.thread_time)
    finally:
        stop.set()
        worker.join(timeout=5)
    # A no-op stage costs ~0 CPU on its own thread however
    # hard a sibling thread burns; process_time charged the
    # sibling to the stage (run19 find_exact p95).
    assert max(samples) < 5.0


def test_prefh_decode_corrupt_key_verbatim():
    assert _decode_key(_encode_key("theme")) == "theme"
    assert _decode_key("prefh_zzzz") == "prefh_zzzz"
    assert _decode_key("prefh_abc") == "prefh_abc"
    # Legacy chunked-base64 keys still decode.
    assert _decode_key(_encode_key("a/b?c")) == "a/b?c"

"""Tests16 holdouts: vacuous-assertion neighbours.

The >988-line test queue was empty (largest test file is 973
lines), so this shard re-read the largest test files and
AST-audited every test for assertions that cannot fail
(`or True`, `in (True, False)`, `d.ok or vision.calls`,
no-assert tests).  Neighbours for each tightened/fixed lane
live here.
"""
import io

import pytest


# ------------------------------------------------ dialog duplicates
def _dialog_surface(vision):
    from tests.friday.test_overlay14_general_holdouts import (
        FakeAudio, FakeWindow)
    from tests.friday.test_vision_closed_loop_holdouts import (
        surface_with_vision)
    window = FakeWindow()
    window.elements = []
    return surface_with_vision(window, FakeAudio(), vision=vision)


def _close_buttons(clicked):
    from tests.friday.test_overlay14_general_holdouts import (
        FakeElement, Rect)
    return (
        FakeElement("Close", "Button", rect=Rect(300, 200, 100, 36),
                    on_invoke=lambda: clicked.append("a")),
        FakeElement("Close", "Button", rect=Rect(300, 400, 100, 36),
                    on_invoke=lambda: clicked.append("b")))


class _Decision:
    button = "close"


def test_dialog_duplicate_close_vision_confirm_clicks_chosen():
    from tests.friday.test_vision_closed_loop_holdouts import (
        FakeVision, verdict)
    vision = FakeVision(verdict(match=True, kind="button",
                                label="Close"))
    surface = _dialog_surface(vision)
    clicked = []
    btn_a, btn_b = _close_buttons(clicked)
    cand = {"buttons": {"close": btn_a, "close2": btn_b},
            "texts": ["Something happened"], "title": "App"}
    gone, tried = surface._activate_dialog_button(
        cand, _Decision(), snapshot=None, goal="", purpose="test")
    assert vision.calls  # ambiguity consulted pixels
    assert clicked == ["a"]  # chosen button, not the duplicate
    assert gone is True and tried == ["invoke"]


def test_dialog_unique_close_zero_vision():
    from tests.friday.test_vision_closed_loop_holdouts import (
        FakeVision, verdict)
    vision = FakeVision(verdict(match=False, kind="button",
                                label="Close"))
    surface = _dialog_surface(vision)
    clicked = []
    btn_a, _btn_b = _close_buttons(clicked)
    cand = {"buttons": {"close": btn_a},
            "texts": ["Something happened"], "title": "App"}
    gone, tried = surface._activate_dialog_button(
        cand, _Decision(), snapshot=None, goal="", purpose="test")
    assert vision.calls == []
    assert clicked == ["a"]
    assert gone is True and tried == ["invoke"]


def test_dialog_distinct_buttons_zero_vision():
    # Close beside Cancel: distinct identities, chosen Close is
    # unique, so structure stays conclusive.
    from tests.friday.test_overlay14_general_holdouts import (
        FakeElement, Rect)
    from tests.friday.test_vision_closed_loop_holdouts import (
        FakeVision, verdict)
    vision = FakeVision(verdict(match=False, kind="button",
                                label="Close"))
    surface = _dialog_surface(vision)
    clicked = []
    btn_a, _ = _close_buttons(clicked)
    cancel = FakeElement(
        "Cancel", "Button", rect=Rect(300, 400, 100, 36),
        on_invoke=lambda: clicked.append("cancel"))
    cand = {"buttons": {"close": btn_a, "cancel": cancel},
            "texts": ["Something happened"], "title": "App"}
    gone, _tried = surface._activate_dialog_button(
        cand, _Decision(), snapshot=None, goal="", purpose="test")
    assert vision.calls == []
    assert clicked == ["a"] and gone is True


# ------------------------------------------------ mean_rank corrupt
def test_mean_rank_corrupt_present_is_sentinel_not_no_data():
    from friday.benchmarks.retrieval import (
        MISSING_RANK, RetrievalMetrics)
    for ranks in ([float("nan")], [float("inf")], [0], [-1],
                  [True], ["2"], [1, float("nan")], [None]):
        assert RetrievalMetrics(
            ranks=ranks).mean_rank == float(MISSING_RANK), ranks
    # Genuine no-data stays 0.0; valid ranks average exactly.
    assert RetrievalMetrics(ranks=[]).mean_rank == 0.0
    assert RetrievalMetrics().mean_rank == 0.0
    assert RetrievalMetrics(ranks=[1, 2, 3]).mean_rank == 2.0
    assert RetrievalMetrics(
        total_scenarios=2, ranks=[1, 3]).mean_rank == 2.0
    assert RetrievalMetrics(
        total_scenarios=3, ranks=[]).mean_rank == float(
            MISSING_RANK)


# ------------------------------------------------ tail limit corrupt
@pytest.mark.parametrize("limit", ["x", "10", True, None, 1.5,
                                   float("nan"), b"10", [10]])
def test_output_tail_corrupt_limit_is_empty(limit):
    from friday.daemon.supervisor import _OutputTail
    tail = _OutputTail(io.BytesIO(b"0123456789"))
    tail.join(timeout=1)
    assert tail.tail_text(limit=limit) == ""
    assert tail.tail_text(limit=4) == "6789"


# ------------------------------------------------ normalize volume
@pytest.mark.parametrize("volume", [True, False, "1", None,
                                    float("nan"), float("inf")])
def test_normalize_corrupt_volume_mutes(volume):
    from friday.voice.interfaces import normalize_pcm
    assert normalize_pcm([0.5] * 10, volume=volume) == \
        b"\x00\x00" * 10
    assert normalize_pcm([0.5] * 10, volume=1.0) != \
        b"\x00\x00" * 10


# ------------------------------------------------ breaker sanitize
def test_breaker_huge_cooldown_defaults_and_earns_probe():
    from friday.router.quota import Breaker
    breaker = Breaker(state="open", opened_at=1000.0,
                      cooldown_s=10 ** 400)
    assert breaker.allows(1000.0) == (False, "circuit_open")
    assert breaker.cooldown_s == 60.0
    assert breaker.allows(1059.0) == (False, "circuit_open")
    assert breaker.allows(1060.0) == (True, "half_open_probe")
    # The single probe slot is consumed.
    assert breaker.allows(1060.0)[0] is False


# ------------------------------------------------ metadata depth
def test_metadata_safety_flag_depth_budget_lanes():
    from friday.actions.result import metadata_safety_flag
    assert metadata_safety_flag({}) is False
    assert metadata_safety_flag({"a": {"b": {}}}) is False
    # Deep but inside the scan budget: proven safe.
    node = cur = {}
    for _ in range(100):
        cur["a"] = {}
        cur = cur["a"]
    assert metadata_safety_flag(node) is False
    # Flag inside budget is found; past budget fails closed.
    node = cur = {}
    for _ in range(100):
        cur["a"] = {}
        cur = cur["a"]
    cur["do_not_retry"] = True
    assert metadata_safety_flag(node) is True
    wide = {f"k{i}": {"x": i} for i in range(3000)}
    assert metadata_safety_flag(wide) is True

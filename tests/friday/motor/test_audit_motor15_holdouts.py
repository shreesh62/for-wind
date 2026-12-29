"""Motor15 holdouts: adapter.wait settles become bounded
discovery-stability/conclusive polls (deadline = old fixed
wait), typed timeouts, unknown discovery never stable.

Fake adapters/clocks only; no app-specific logic is trained
here -- Paint/CapCut are unseen proof surfaces, the settle
helper is generic.
"""
import re

from friday.motor.paint import (
    PaintCommand, PaintElement, SimulatedPaintSurface,
    run_paint)
from friday.motor.settle import element_signature, settle_poll
from friday.overlay.geometry import Rect


class _Clock:
    def __init__(self):
        self.t = 100.0
        self.waits = []

    def __call__(self):
        return self.t

    def wait(self, seconds):
        assert 0 < seconds <= 1.0
        self.waits.append(seconds)
        self.t += seconds


def _els(*names):
    return [PaintElement(name, "button",
                         Rect(10 * i, 0, 40, 40))
            for i, name in enumerate(names)]


def _scripted(script):
    """discover() replaying script entries (list = elements,
    Exception = raise); last entry repeats."""
    state = {"i": 0}

    def discover():
        entry = script[min(state["i"], len(script) - 1)]
        state["i"] += 1
        if isinstance(entry, Exception):
            raise entry
        return entry

    return discover


def _poll(script, clock, **kw):
    kw.setdefault("signature", element_signature)
    return settle_poll(_scripted(script), timeout_s=0.4,
                       wait=clock.wait, clock=clock, **kw)


def test_baseline_change_then_stable_returns_early():
    clock = _Clock()
    out = _poll([_els("Editor"), _els("Editor")], clock,
                baseline_signature=element_signature(
                    _els("Home")))
    assert out.met is True
    assert out.timed_out is False
    assert out.attempts == 2
    assert clock.waits == [0.1]          # << old 0.4s wait
    assert out.elapsed_s < 0.4


def test_unchanged_baseline_never_early_proof():
    # Effect not yet manifested: signature identical to the
    # pre-action baseline is stable but proves nothing, so
    # the full old wait runs and the outcome is typed.
    clock = _Clock()
    out = _poll([_els("Home")], clock,
                baseline_signature=element_signature(
                    _els("Home")))
    assert out.met is False
    assert out.timed_out is True
    assert abs(sum(clock.waits) - 0.4) < 1e-9
    assert [e.name for e in out.value] == ["Home"]


def test_never_stabilises_deadline_typed_timeout():
    clock = _Clock()
    flip = {"n": 0}

    def discover():
        flip["n"] += 1
        return _els("A" if flip["n"] % 2 else "B")

    out = settle_poll(
        discover, timeout_s=0.4, wait=clock.wait, clock=clock,
        baseline_signature=element_signature(_els("Home")),
        signature=element_signature)
    assert out.met is False
    assert out.timed_out is True
    assert abs(sum(clock.waits) - 0.4) < 1e-9
    assert max(clock.waits) <= 0.1       # never overshoots


def test_discovery_raises_then_stabilises():
    clock = _Clock()
    out = _poll([RuntimeError("uia gone"),
                 RuntimeError("uia gone"),
                 _els("Editor"), _els("Editor")], clock,
                baseline_signature=element_signature(
                    _els("Home")))
    assert out.met and out.settle_error == ""
    assert out.attempts == 4


def test_discovery_always_raises_unknown_not_empty():
    clock = _Clock()
    out = _poll([RuntimeError("uia gone")], clock,
                baseline_signature=element_signature(
                    _els("Home")))
    assert out.met is False
    assert out.timed_out is True
    assert out.value is None             # unknown, not empty
    assert out.settle_error == "RuntimeError: uia gone"
    assert abs(sum(clock.waits) - 0.4) < 1e-9


def test_empty_discovery_is_unknown_never_stable():
    clock = _Clock()
    out = _poll([[]], clock,
                baseline_signature=element_signature(
                    _els("Home")))
    assert out.met is False
    assert out.timed_out is True
    assert out.settle_error == \
        "discovery unknown (empty/failed scan)"


def test_signature_change_resets_stability():
    # Conclusive holds throughout, but the signature moves
    # B -> C: stability must restart, so this settles on
    # the third poll, not the second.
    clock = _Clock()
    out = _poll([_els("Clip", "B"), _els("Clip", "C"),
                 _els("Clip", "C")], clock,
                conclusive=lambda els: any(
                    e.name == "Clip" for e in els),
                require_stable=True)
    assert out.met and out.attempts == 3
    assert clock.waits == [0.1, 0.1]


def test_conclusive_immediate_costs_no_wait():
    clock = _Clock()
    out = _poll([_els("Marker")], clock,
                conclusive=lambda els: True)
    assert out.met and out.attempts == 1
    assert clock.waits == []


def test_cancellation_honoured_between_polls():
    clock = _Clock()
    out = settle_poll(
        _scripted([_els("A"), _els("B")]), timeout_s=0.4,
        wait=clock.wait, clock=clock,
        cancelled=lambda: len(clock.waits) >= 1,
        baseline_signature=element_signature(_els("Home")),
        signature=element_signature)
    assert out.cancelled and not out.met
    assert not out.timed_out
    assert sum(clock.waits) < 0.4


def test_noop_wait_cannot_busy_spin():
    # Simulated adapter wait() returns instantly and the
    # clock never advances: attempt cap still ends the poll.
    calls = {"n": 0}

    def discover():
        calls["n"] += 1
        return _els("A" if calls["n"] % 2 else "B")

    out = settle_poll(
        discover, timeout_s=0.4, wait=lambda s: None,
        clock=lambda: 100.0,
        baseline_signature=element_signature(_els("Home")),
        signature=element_signature)
    assert out.timed_out is True
    assert out.attempts == 5


# ------------------------------------------- Paint integration
class _ScriptedPaint(SimulatedPaintSurface):
    """Size menu appears in pure observation only from the
    Nth observe call; wait() advances a fake clock."""

    def __init__(self, menu_from):
        super().__init__()
        self.menu_from = menu_from
        self.observes = 0
        self.clock = _Clock()

    def observe_elements(self):
        self.observes += 1
        els = super().elements()
        if self.observes < self.menu_from:
            els = [e for e in els if not re.fullmatch(
                r"\d+px", e.name.strip().lower())]
        return els

    def wait(self, seconds):
        self.clock.wait(seconds)


def test_paint_size_menu_settles_early(tmp_path):
    surface = _ScriptedPaint(menu_from=2)
    cmd = PaintCommand(
        subject="star",
        save_path=str(tmp_path / "star.png"))
    result = run_paint(cmd, surface, sleeper=lambda s: None,
                       clock=surface.clock)
    assert result.ok, result.error
    assert "size=4px" in result.selections
    assert result.settle_timed_out == []
    # Size settle waited in 0.1s poll chunks totalling 0.2s,
    # never the old fixed 0.25s dwell.
    assert 0.25 not in surface.clock.waits
    assert surface.observes == 3


def test_paint_size_menu_never_appears_typed_timeout(tmp_path):
    surface = _ScriptedPaint(menu_from=10 ** 9)
    cmd = PaintCommand(
        subject="star",
        save_path=str(tmp_path / "star.png"))
    result = run_paint(cmd, surface, sleeper=lambda s: None,
                       clock=surface.clock)
    # Downstream still decides: unlabelled menu keeps the
    # default size and the drawing proceeds, but the settle
    # timeout is typed on the result, not hidden.
    assert result.ok, result.error
    assert result.settle_timed_out == ["select_size"]
    assert any("size=menu-unlabelled" in s
               for s in result.selections)

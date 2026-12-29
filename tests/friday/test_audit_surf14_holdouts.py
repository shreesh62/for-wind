"""Audit surf14 holdouts: surfaces fixed sleeps -> bounded polls.

Fake clock/sleeper prove: an already-met condition costs ~0
sleep, timeout is typed and never success, cancellation is
honoured, worst-case total sleep never exceeds the old fixed
sleep, and converted sites behave end-to-end.  Names/tracks
are unseen; no test logic in production.
"""
from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from friday.human.surfaces import (
    DesktopSurface, SurfaceUnavailable, TaskCancelled)
from friday.windows.audio import MediaState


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


class FakeAudio:
    def __init__(self, states):
        self.states = list(states)
        self.actions = []

    def now_playing(self, prefer_app=""):
        if len(self.states) > 1:
            return self.states.pop(0)
        return self.states[0]

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        return "evidence: playback"


def make_surface(clock, **overrides):
    kwargs = dict(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [],
        audio=FakeAudio([None]),
        sleeper=clock.sleep,
        clock=clock,
        pointer_guard_factory=lambda **kw:
        contextlib.nullcontext(SimpleNamespace(
            evidence="pointer restored")),
        desktop_awareness_enabled=False)
    kwargs.update(overrides)
    return DesktopSurface(**kwargs)


# ---------------------------------------------------------- helper
def test_poll_already_met_costs_no_sleep():
    clock = FakeClock()
    surface = make_surface(clock)
    out = surface._poll_until(
        lambda: (True, "ready"), timeout_s=0.9, interval_s=0.15)
    assert out.met is True
    assert out.value == "ready"
    assert out.attempts == 1
    assert clock.slept == []
    assert out.elapsed_s == 0.0
    assert surface._last_poll_outcome is out


def test_poll_timeout_typed_never_success_worst_case_bounded():
    clock = FakeClock()
    surface = make_surface(clock)
    out = surface._poll_until(
        lambda: (False, "still loading"),
        timeout_s=0.3, interval_s=0.1)
    assert out.met is False and out.timed_out is True
    assert out.cancelled is False and out.value == "still loading"
    assert sum(clock.slept) == pytest.approx(0.3)  # == old fixed


def test_poll_cancellation_honoured_before_and_during():
    clock = FakeClock()
    surface = make_surface(clock)
    surface.set_cancel_check(lambda: True)
    with pytest.raises(TaskCancelled):
        surface._poll_until(
            lambda: (True, 1), timeout_s=0.3, interval_s=0.1)
    assert clock.slept == []

    clock2 = FakeClock()
    surface2 = make_surface(clock2)
    state = {"cancel": False}
    surface2.set_cancel_check(lambda: state["cancel"])
    orig_sleep = clock2.sleep

    def sleep_then_cancel(seconds):
        orig_sleep(seconds)
        state["cancel"] = True

    surface2._sleep = sleep_then_cancel
    with pytest.raises(TaskCancelled):
        surface2._poll_until(
            lambda: (False, None), timeout_s=5.0, interval_s=0.1)
    assert clock2.now == pytest.approx(0.1)


def test_poll_noop_sleeper_cannot_busy_spin():
    surface = make_surface(FakeClock())
    surface._sleep = lambda seconds: None
    surface._clock = lambda: 0.0
    calls = {"n": 0}

    def check():
        calls["n"] += 1
        return False, None

    out = surface._poll_until(check, timeout_s=0.7, interval_s=0.175)
    assert out.timed_out is True
    assert out.met is False
    assert calls["n"] == 5  # attempt cap, not wall-clock spin
    assert out.attempts == 5


# ------------------------------------------- converted site: exact
def _track(playing):
    return MediaState(
        "Amber Quarry", "The Hollow Pines", playing,
        "Spotify.exe", position_s=12.0, duration_s=231.0,
        album="Sediment")


def test_exact_rescue_polls_instead_of_fixed_settle():
    clock = FakeClock()
    # Paused exact, still paused on first poll sample, then
    # playing exact: success after one 0.1 interval, not 0.3.
    audio = FakeAudio([_track(False), _track(False),
                       _track(True)])
    surface = make_surface(clock, audio=audio)
    surface._confirm_advancing = (
        lambda audio, query, current, deadline=None: current)
    result = surface._exact_advancing_rescue_inner(
        audio, "Amber Quarry by The Hollow Pines")
    assert result.title == "Amber Quarry"
    assert result.playing is True
    assert audio.actions == ["play"]
    assert sum(clock.slept) == pytest.approx(0.1)
    assert surface._last_poll_outcome.met is True


def test_exact_rescue_timeout_is_none_not_success():
    clock = FakeClock()
    audio = FakeAudio([_track(False)])
    surface = make_surface(clock, audio=audio)
    confirmed = []
    surface._confirm_advancing = (
        lambda *a, **kw: confirmed.append(1))
    result = surface._exact_advancing_rescue_inner(
        audio, "Amber Quarry by The Hollow Pines")
    assert result is None
    assert confirmed == []
    assert sum(clock.slept) == pytest.approx(0.3)  # old fixed max
    assert surface._last_poll_outcome.timed_out is True
    assert surface._last_poll_outcome.met is False


# ------------------------------------- converted site: search URI
def _navigate_surface(clock, candidates_seq, focus_seq):
    surface = make_surface(clock)
    calls = {"launch": [], "focus": 0, "dismiss": 0, "repair": 0}
    surface._close_quick_search_overlay = lambda deadline: True
    surface._launch = lambda target, **kw: calls["launch"].append(
        target)
    seq = list(candidates_seq)

    def candidates():
        return seq.pop(0) if len(seq) > 1 else seq[0]

    surface._spotify_window_candidates = candidates
    focus = list(focus_seq)

    def do_focus():
        calls["focus"] += 1
        outcome = focus.pop(0) if len(focus) > 1 else focus[0]
        if isinstance(outcome, Exception):
            raise outcome
        surface._spotify_foreground_state = "foreground"
        return outcome

    surface._focus_spotify_window = do_focus
    surface._dismiss_spotify_promo = (
        lambda deadline: calls.__setitem__(
            "dismiss", calls["dismiss"] + 1))
    surface._repair_search_query = (
        lambda query, deadline=None: calls.__setitem__(
            "repair", calls["repair"] + 1))
    return surface, calls


def test_search_uri_window_appearing_early_saves_settle():
    clock = FakeClock()
    win = SimpleNamespace(hwnd=7)
    surface, calls = _navigate_surface(
        clock, [[], [win]], [win])
    surface._spotify_navigate_search_uri("Amber Quarry")
    assert calls["focus"] == 1
    assert calls["dismiss"] == 1 and calls["repair"] == 1
    assert sum(clock.slept) == pytest.approx(0.15)  # not 0.3


def test_search_uri_cold_launch_worst_case_is_old_fixed_total():
    clock = FakeClock()
    win = SimpleNamespace(hwnd=7)
    surface, calls = _navigate_surface(
        clock, [[]],
        [SurfaceUnavailable("no window yet"), win])
    surface._spotify_navigate_search_uri("Amber Quarry")
    # Focus still attempted once per phase; total sleep is
    # exactly the old 0.3 + 0.7, never more.
    assert calls["focus"] == 2
    assert sum(clock.slept) == pytest.approx(1.0)
    assert surface._last_poll_outcome.timed_out is True


def test_search_uri_cancellation_stops_before_focus():
    clock = FakeClock()
    win = SimpleNamespace(hwnd=7)
    surface, calls = _navigate_surface(clock, [[win]], [win])
    surface.set_cancel_check(lambda: True)
    with pytest.raises(TaskCancelled):
        surface._spotify_navigate_search_uri("Amber Quarry")
    assert calls["focus"] == 0 and clock.slept == []

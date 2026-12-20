"""Jiwa mechanism adoption (AryaBandhu/jiwa v0.9.2, MIT, Opensky
derivative; code read, never executed -- these tests are JARVIS's
own evidence for the reimplementations).

Adopted: glide, badges/target box, track/follow fail-closed,
hover-disambiguate-confirm-reverify.  Rejected and pinned absent:
overshoot/tremor, hands-free confirm, approved-click following.
"""
import math

import pytest

from friday.human.pointer_layout import animate_pointer
from friday.overlay.animation import glide_duration_ms, glide_path
from friday.overlay.geometry import Rect
from friday.overlay.hover import HoverSession, resolve_choice
from friday.overlay.render import draw_commands
from friday.overlay.tracking import ControlIdentity, reidentify, track


def _id(cid="save", centre=(100.0, 100.0), **kw):
    return ControlIdentity(window_id="w1", control_id=cid,
                           role="button", name="Save",
                           centre=centre, **kw)


# ---------------------------------------------------------------- glide
@pytest.mark.parametrize("distance", [0, 2, 10, 100, 500, 2000, 8000])
def test_glide_duration_capped_198(distance):
    ms = glide_duration_ms(distance)
    assert ms <= 198
    assert glide_duration_ms(distance, slow=True) <= 330


@pytest.mark.parametrize("start,end", [
    ((0, 0), (1000, 0)), ((1900, 1000), (100, 100)),
    ((-1800, 500), (3000, -100)), ((0, 0), (0, 900)),
    ((500, 500), (505, 502)),
])
def test_glide_segment_contained_exact_no_overshoot(start, end):
    frames = glide_path(start, end, fps=60)
    assert (frames[-1].x, frames[-1].y) == end
    assert frames[-1].t_ms <= 198
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy) or 1
    for f in frames:
        # On the segment: cross product ~0, projection in [0, dist].
        cross = abs((f.x - start[0]) * dy - (f.y - start[1]) * dx)
        assert cross / dist < 0.01
        proj = ((f.x - start[0]) * dx + (f.y - start[1]) * dy) / dist
        assert -0.01 <= proj <= dist + 0.01
    assert glide_path(start, end, fps=60) == frames  # deterministic


def test_glide_reduced_motion_and_bounds():
    frames = glide_path((0, 0), (1500, 900), reduced_motion=True)
    assert [(f.x, f.y) for f in frames] == [(1500, 900)]
    frames = glide_path((-100, 30), (1500, 30), fps=60,
                        bounds=(0, 0, 1600, 900))
    assert all(0 <= f.x <= 1599 for f in frames[1:-1])
    assert (frames[-1].x, frames[-1].y) == (1500, 30)


def test_animate_pointer_abort_per_frame_never_forces_target():
    sets = []
    calls = {"n": 0}

    def abort():
        calls["n"] += 1
        return calls["n"] > 4

    positions = animate_pointer(lambda: (0, 0), sets.append,
                                (1000, 0), abort=abort,
                                sleeper=lambda s: None)
    assert positions == sets
    assert (1000, 0) not in sets  # aborted: nothing forced


def test_animate_pointer_skips_late_frames():
    sets = []
    now = [0.0]

    def slow_sleep(delay):
        now[0] += delay + 0.05  # every frame lands 50ms late

    positions = animate_pointer(lambda: (0, 0), sets.append,
                                (1000, 0), sleeper=slow_sleep,
                                clock=lambda: now[0])
    assert positions[-1] == (1000, 0)
    assert len(positions) < 12  # backlog skipped, not queued


def test_animate_pointer_exact_arrival():
    sets = []
    positions = animate_pointer(lambda: (10, 10), sets.append,
                                (900, 400), sleeper=lambda s: None)
    assert positions[-1] == (900, 400)
    assert max(p[0] for p in positions) <= 900


# ------------------------------------------------------- badges / box
def test_numbered_badges_and_padded_clamped_target_box():
    frame = {"visible": True, "x": 100, "y": 100, "color": "#39d0ff",
             "highlight": {"x": 5, "y": 5, "w": 80, "h": 30},
             "badges": [{"number": 1, "x": 50, "y": 50},
                        {"number": 2, "x": 200, "y": 50}],
             "label": "Save"}
    cmds = draw_commands(frame, bounds=Rect(0, 0, 300, 200))
    box = next(c for c in cmds if c["op"] == "round_rect"
               and c["rect"]["w"] > 80)
    assert box["rect"]["x"] == 0  # padded then clamped
    assert box["rect"]["w"] == 95
    texts = [c["text"] for c in cmds if c["op"] == "text"]
    assert "1" in texts and "2" in texts and "Save" in texts


# ---------------------------------------------------------------- track
def test_track_same_control_same_place():
    result = track(_id(), lambda: [_id()])
    assert result.ok and result.centre == (100.0, 100.0)
    assert not result.followed


def test_track_follows_moved_control_bounded():
    observations = iter([[_id(centre=(300.0, 100.0))],
                         [_id(centre=(300.0, 100.0))]])
    result = track(_id(), lambda: next(observations))
    assert result.ok and result.followed
    assert result.centre == (300.0, 100.0)
    assert result.attempts == 2


def test_track_approved_click_never_follows():
    result = track(_id(), lambda: [_id(centre=(300.0, 100.0))],
                   approved=True)
    assert not result.ok and result.nothing_clicked
    assert "never follows" in result.reason


@pytest.mark.parametrize("candidates,why", [
    ([], "gone"),
    ([_id(), _id()], "duplicate"),
    ([_id(cid="other")], "different id"),
    ([ControlIdentity("w2", "save", "button", "Save",
                      centre=(100.0, 100.0))], "window switch"),
    ([ControlIdentity("w1", "save", "button", "Delete",
                      centre=(100.0, 100.0))], "renamed"),
    ([ControlIdentity("w1", "save", "link", "Save",
                      centre=(100.0, 100.0))], "re-roled"),
])
def test_track_fail_closed(candidates, why):
    result = track(_id(), lambda: candidates)
    assert not result.ok, why
    assert result.nothing_clicked


def test_track_kept_moving_fails_after_bound():
    centres = iter([(200.0, 100.0), (300.0, 100.0),
                    (400.0, 100.0), (500.0, 100.0)])
    result = track(_id(), lambda: [_id(centre=next(centres))])
    assert not result.ok and result.attempts == 3


def test_track_hit_test_covered_and_observe_failure():
    result = reidentify(_id(), [_id()], hit_test_id="overlay")
    assert not result.ok
    def boom():
        raise RuntimeError("uia gone")
    assert not track(_id(), boom).ok


# ---------------------------------------------------------------- hover
def _candidates():
    return [_id("a", (100.0, 100.0)), _id("b", (300.0, 100.0)),
            _id("c", (500.0, 100.0))]


@pytest.mark.parametrize("text,want", [
    ("right wala", "c"), ("left wala", "a"), ("dusra", "b"),
    ("second one", "b"), ("2", "b"), ("pehla", "a"),
    ("aakhri wala", "c"), ("teesra", "c"),
])
def test_resolve_choice_hinglish_ordinals(text, want):
    assert resolve_choice(text, _candidates()).control_id == want


def test_resolve_choice_unknown_is_none():
    assert resolve_choice("woh wala", _candidates()) is None
    assert resolve_choice("dusra", []) is None


def test_hover_disambiguate_confirm_reverify():
    now = [1000.0]
    session = HoverSession.start(_id("a", (100.0, 100.0)),
                                 candidates=_candidates(),
                                 clock=lambda: now[0])
    assert [b["number"] for b in session.badges()] == [1, 2, 3]
    assert session.disambiguate("right wala")
    assert session.identity.control_id == "c"
    now[0] += 10
    result = session.confirm(pointer_now=(500.0, 100.0),
                             window_now="w1",
                             observed=_candidates())
    assert result["ok"] and result["centre"] == (500.0, 100.0)


@pytest.mark.parametrize("mutate,why", [
    (lambda s, now: now.__setitem__(0, now[0] + 16), "expired"),
    (lambda s, now: None, "window"),
    (lambda s, now: None, "pointer moved"),
    (lambda s, now: None, "moved target"),
    (lambda s, now: None, "duplicate"),
])
def test_hover_confirm_fail_closed(mutate, why):
    now = [1000.0]
    session = HoverSession.start(_id("b", (300.0, 100.0)),
                                 candidates=_candidates(),
                                 clock=lambda: now[0])
    mutate(session, now)
    kwargs = dict(pointer_now=(300.0, 100.0), window_now="w1",
                  observed=_candidates())
    if why == "window":
        kwargs["window_now"] = "w2"
    elif why == "pointer moved":
        kwargs["pointer_now"] = (600.0, 400.0)
    elif why == "moved target":
        kwargs["observed"] = [_id("b", (350.0, 100.0))]
    elif why == "duplicate":
        kwargs["observed"] = [_id("b", (300.0, 100.0)),
                              _id("b", (300.0, 100.0))]
    result = session.confirm(**kwargs)
    assert not result["ok"], why
    assert result["nothing_clicked"]
    # Invalidated: a second confirm cannot resurrect it.
    assert not session.confirm(
        pointer_now=(300.0, 100.0), window_now="w1",
        observed=_candidates())["ok"]

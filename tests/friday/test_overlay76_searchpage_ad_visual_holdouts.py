"""Overlay76 holdouts: search-page exact activation, media-next
advertisement rejection on every route, final-visual recovery
that actually triggers.

Generalised from overlay75 PC smoke (installer 86 green, smoke
1 PASS / 2 FAIL / 1 UNVERIFIED): exact-play errored
SurfaceUnavailable ending on a search page whose exact rows sat
visible unactivated; next claimed done landing on an
advertisement (title=artist, no album, ~30s); foreground target
exposed 0.4928 with visual recovery changing nothing.
Songs/artists/apps/geometry here are unseen; no test logic.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="First Pressing", pos=40.0,
          dur=214.0, playing=True, **kw):
    return MediaState(title, artist, playing, "Spotify.exe",
                      position_s=pos, duration_s=dur,
                      album=album, **kw)


class Rect:
    def __init__(self, left=0, top=0, width=300, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class _Info:
    def __init__(self, name, role, rect):
        self.name = name
        self.control_type = role
        self.rectangle = rect


class FakeElement:
    def __init__(self, name, role="Text", rect=None):
        self.element_info = _Info(name, role, rect or Rect())


class FakeAudio:
    def __init__(self, state, on_next=None):
        self.media_state = state
        self.on_next = on_next
        self.actions = []
        self.sequence = None

    def now_playing(self, prefer_app=""):
        if self.sequence:
            return self.sequence.pop(0)
        return self.media_state

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        if action == "play":
            self.media_state.playing = True
        if action == "next" and self.on_next:
            self.on_next()
        return "evidence: playback"

    def advance(self, seconds):
        m = self.media_state
        if m.playing and m.position_s is not None:
            m.position_s += seconds


def make_surface(audio, windows=None, **kw):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: windows or [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True, **kw)
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._click_ad_skip_if_offered = (
        lambda deadline=None: False)
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground"))
    surface._spotify_foreground_state = "foreground"
    surface.keys = []
    surface.press_key = lambda key: surface.keys.append(key)
    return surface


BEFORE = lambda: media(  # noqa: E731
    "Paper Observatory", "The Larkspur Union",
    album="Field Notes", pos=120.0, dur=260.0)
AD = lambda pos=3.0: media(  # noqa: E731
    "Northwind Grocers", "Northwind Grocers", album="",
    pos=pos, dur=30.0)


# -- media-next advertisement rejection, all routes -----------

def test_verify_skip_second_sample_ad_rejected():
    # First sample a genuine different track, advertisement
    # inserted before the advancing second sample: the second
    # sample is judged too, never accepted unchecked.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    genuine = media("Glass Meridian", "The Larkspur Union",
                    album="Field Notes", pos=1.0, dur=200.0)
    audio.sequence = [genuine, AD(pos=4.0)]
    status, landed = surface._verify_skip(
        audio, "next", BEFORE(), budget_s=5.0)
    assert status == "ad"
    assert landed.title == "Northwind Grocers"


def test_vision_after_skip_never_overrides_ad():
    audio = FakeAudio(AD())
    surface = make_surface(audio)
    assert surface._vision_after_skip(
        "next", AD(), before=BEFORE()) is False
    fragment = media("Winter Sale Starts Friday", "Some Shop",
                     album="", pos=2.0, dur=28.0)
    assert surface._vision_after_skip(
        "next", fragment, before=BEFORE()) is False


def test_late_skip_acceptance_rejects_ad_landing():
    audio = FakeAudio(AD())
    surface = make_surface(audio)
    assert surface._late_skip_acceptance(
        audio, "next", BEFORE(), budget_s=3.0) is None


def test_media_next_ad_then_genuine_after_wait():
    audio = FakeAudio(BEFORE())
    genuine = media("Glass Meridian", "The Larkspur Union",
                    album="Field Notes", pos=1.0, dur=200.0)
    audio.on_next = lambda: setattr(
        audio, "media_state", AD())
    surface = make_surface(audio)
    surface._foreground_media_final = (
        lambda media_, action: "; media window foreground")
    surface._wait_out_ad = (
        lambda audio_, query, media_, deadline,
        previous=None: setattr(
            audio, "media_state", genuine))
    out = surface._media_skip(audio, "next", BEFORE())
    assert "Glass Meridian" in out
    assert "Northwind" not in out


def test_legit_short_and_self_titled_tracks_accepted():
    # Combined evidence only: a short track carrying its
    # album, and a self-titled long track with no album
    # metadata, are genuine next tracks.
    for landed in (
            media("Interlude in Amber", "The Larkspur Union",
                  album="Field Notes", pos=1.0, dur=42.0),
            media("Larkspur Union", "Larkspur Union",
                  album="", pos=1.0, dur=231.0),
            media("Larkspur Union", "Larkspur Union",
                  album="Larkspur Union", pos=1.0, dur=35.0)):
        audio = FakeAudio(landed)
        surface = make_surface(audio)
        status, _m = surface._verify_skip(
            audio, "next", BEFORE(), budget_s=5.0)
        assert status == "ok", landed


# -- exact-play search-page recovery ---------------------------

def _search_page_surface(audio, elements, click):
    surface = make_surface(audio)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    surface._click_control = click
    surface._settled_advancing = (
        lambda audio_, query, media_, deadline=None: media_)
    return surface


def test_exact_play_recovers_rows_on_search_page():
    # Every navigation strategy errors after landing on the
    # search page; exact rows sit visible unactivated while
    # another track sits paused.  Recovery activates them.
    exact = media("Cedar Almanac", "June Harbor",
                  pos=1.0, dur=201.0)
    audio = FakeAudio(media(
        "Orchard Static", "June Harbor", pos=35.0,
        dur=220.0, playing=False))
    elements = [
        FakeElement("Cedar+Almanac+by+June+Harbor", "Edit",
                    Rect(300, 60, 500, 36)),
        FakeElement("Play Cedar Almanac by June Harbor",
                    "Button", Rect(300, 200, 60, 40)),
        FakeElement("Cedar Almanac June Harbor Field Notes",
                    "ListItem", Rect(300, 260, 700, 48)),
    ]
    clicks = []

    def click(ctrl, **kw):
        clicks.append(surface._element_name(ctrl))
        audio.media_state = exact
        return True

    surface = _search_page_surface(audio, elements, click)
    for name in ("_spotify_navigate_ctrl_k",
                 "_spotify_navigate_search_box",
                 "_spotify_navigate_search_flat",
                 "_spotify_navigate_search_uri"):
        setattr(surface, name, (
            lambda query, deadline=None: (
                _ for _ in ()).throw(
                    SurfaceUnavailable("navigation died"))))
    out = surface._spotify_search_play_inner(
        audio, "Cedar Almanac by June Harbor")
    assert "Cedar Almanac" in out
    assert clicks and "Cedar Almanac" in clicks[0]


def test_search_page_recovery_escalates_activation():
    # Pointer-free invoke starts nothing / cannot click;
    # coordinate activation on the same exact row succeeds.
    exact = media("Velvet Cartographer", "Ana Mireles",
                  pos=1.0, dur=187.0)
    audio = FakeAudio(media(
        "Orchard Static", "Ana Mireles", pos=35.0,
        dur=220.0, playing=False))
    elements = [FakeElement(
        "Play Velvet Cartographer by Ana Mireles",
        "Button", Rect(300, 200, 60, 40))]
    attempts = []

    def click(ctrl, **kw):
        attempts.append(kw.get("prefer_invoke"))
        if len(attempts) == 1:
            return False
        audio.media_state = exact
        return True

    surface = _search_page_surface(audio, elements, click)
    landed = surface._search_page_exact_recovery(
        audio, "Velvet Cartographer by Ana Mireles", set())
    assert landed is not None
    assert landed.title == "Velvet Cartographer"
    assert len(attempts) >= 2


def test_search_page_recovery_refuses_bare_title_only():
    audio = FakeAudio(media(
        "Orchard Static", "Ana Mireles", playing=False))
    elements = [FakeElement("Velvet Cartographer", "Text",
                            Rect(300, 200, 300, 30))]
    clicks = []
    surface = _search_page_surface(
        audio, elements,
        lambda ctrl, **kw: clicks.append(ctrl) or True)
    assert surface._search_page_exact_recovery(
        audio, "Velvet Cartographer by Ana Mireles",
        set()) is None
    assert clicks == []


def test_search_page_recovery_refuses_under_open_overlay():
    audio = FakeAudio(media(
        "Orchard Static", "Ana Mireles", playing=False))
    elements = [
        FakeElement("Shift+Enter", "Text"),
        FakeElement("Play", "Text"),
        FakeElement("Enter", "Text"),
        FakeElement("Open", "Text"),
        FakeElement("Play Velvet Cartographer by Ana Mireles",
                    "Button", Rect(300, 200, 60, 40)),
    ]
    clicks = []
    surface = _search_page_surface(
        audio, elements,
        lambda ctrl, **kw: clicks.append(ctrl) or True)
    surface._ensure_quick_search_closed = (
        lambda budget_s=12.0, detect=False: False)
    assert surface._search_page_exact_recovery(
        audio, "Velvet Cartographer by Ana Mireles",
        set()) is None
    assert clicks == []


# -- final-visual recovery actually triggers -------------------

def test_final_visual_resize_placement_half_covered_large():
    # Large foreground target half-covered; maximise cannot
    # help (already large) and no same-size shift fits.
    # Resize-placement into the uncovered region recovers.
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(750, 0, 750, 900))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1500, 900))
    moves = []

    def mover(hwnd, x, y, w, h):
        moves.append((hwnd, x, y, w, h))
        object.__setattr__(target, "rect", (x, y, w, h))
        return True

    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(
        audio, windows=[occluder, target],
        window_mover=mover,
        window_maximizer=lambda hwnd: False)
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files")
    assert ok is True, note
    assert moves and moves[0][3] < 1500  # resized to fit
    assert "exposed=" in note


def test_final_visual_settled_drop_triggers_recovery():
    # Exposed above threshold on first read, just under on
    # the settled retake: maximise/relocate must trigger on
    # the settled state, same round.
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(620, 0, 380, 800))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1000, 800))
    maximized = []
    moves = []

    def mover(hwnd, x, y, w, h):
        moves.append((hwnd, x, y, w, h))
        object.__setattr__(target, "rect", (x, y, w, h))
        return True

    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(
        audio, windows=[occluder, target],
        window_mover=mover,
        window_maximizer=lambda hwnd: (
            maximized.append(hwnd), False)[1])
    real_sleep = surface._sleep
    dropped = [False]

    def sleep(seconds):
        real_sleep(seconds)
        if not dropped[0]:
            dropped[0] = True
            # Cover grows: settled exposed drops under 0.5.
            object.__setattr__(
                occluder, "rect", (480, 0, 520, 800))

    surface._sleep = sleep
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files")
    assert maximized == [9]
    assert moves
    assert ok is True, note


def test_final_visual_second_relocation_attempt():
    # First relocation is clamped by the OS and changes
    # little; a second bounded attempt with fresh geometry
    # still runs instead of giving up after one try.
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(500, 0, 500, 800))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1000, 800))
    far = WindowInfoLite(
        11, "Other", 5, "other.exe", foreground=False,
        rect=(1600, 0, 300, 800))
    moves = []

    def mover(hwnd, x, y, w, h):
        moves.append((hwnd, x, y, w, h))
        if len(moves) == 1:
            object.__setattr__(
                target, "rect", (0, 0, 1000, 800))
        else:
            object.__setattr__(target, "rect", (x, y, w, h))
        return True

    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(
        audio, windows=[occluder, target, far],
        window_mover=mover,
        window_maximizer=lambda hwnd: False)
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files")
    assert len(moves) >= 2
    assert ok is True, note


def test_final_visual_unrecoverable_stays_honest():
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(0, 0, 1450, 900))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1500, 900))
    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(
        audio, windows=[occluder, target],
        window_mover=lambda *a: False,
        window_maximizer=lambda hwnd: False)
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files", max_rounds=2)
    assert ok is False
    assert "NOT verified exposed" in note

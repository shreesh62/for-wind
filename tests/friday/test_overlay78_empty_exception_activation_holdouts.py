"""Overlay78 holdouts: empty-message exceptions in the
activation path must neither hide their type nor kill
every activation mode identically.

Generalised from overlay77 PC smoke (installer 88 green,
smoke 3 PASS / 1 FAIL): exact rows visible on a search
page, yet invoke/auto/open+page-play all raised an
exception with empty str(exc) ("raised: ;"), same empty
error on the Ctrl+K strategy, candidate_attempts=0.
Songs/artists/geometry here are unseen; no test logic in
production.
"""
from __future__ import annotations

import queue

from friday.human.surfaces import DesktopSurface, _exc_note
from friday.human.vision_loop import Expectation
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="Copper Vale", pos=40.0,
          dur=214.0, playing=True):
    return MediaState(title, artist, playing, "Spotify.exe",
                      position_s=pos, duration_s=dur,
                      album=album)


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
        self.invoked = False

    def invoke(self):
        self.invoked = True


class FakeAudio:
    def __init__(self, state):
        self.media_state = state
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        return "evidence: playback"

    def advance(self, seconds):
        m = self.media_state
        if m.playing and m.position_s is not None:
            m.position_s += seconds


def make_surface(audio):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground"))
    surface._spotify_foreground_state = "foreground"
    surface.keys = []
    surface.press_key = lambda key: surface.keys.append(key)
    surface._settled_advancing = (
        lambda audio_, query, media_, deadline=None: media_)
    return surface


QUERY = "Paper Lanterns by The Alder Society"
EXACT = lambda: media(  # noqa: E731
    "Paper Lanterns", "The Alder Society", pos=1.0,
    dur=198.0)
PAUSED = lambda: media(  # noqa: E731
    "Winter Arithmetic", "The Alder Society", pos=90.0,
    dur=240.0, playing=False)
ROW = lambda: FakeElement(  # noqa: E731
    "Paper Lanterns The Alder Society Copper Vale",
    "ListItem", Rect(300, 260, 700, 48))
PLAY = lambda: FakeElement(  # noqa: E731
    "Play Paper Lanterns by The Alder Society",
    "Button", Rect(300, 200, 60, 40))


def test_exc_note_names_empty_exception_types():
    assert _exc_note(TimeoutError()) == \
        "TimeoutError (empty message)"
    assert _exc_note(queue.Empty()) == \
        "Empty (empty message)"
    assert _exc_note(StopIteration()) == \
        "StopIteration (empty message)"
    assert _exc_note(ValueError("boom")) == \
        "ValueError: boom"


def test_click_scan_empty_raise_direct_activation_recovers():
    # Presence scan proves exact rows; the click-scan layer
    # raises an empty-message exception in every mode.
    # Recovery must activate the presence controls directly.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, [PLAY(), ROW()]))

    def click_row(query, **kw):
        raise TimeoutError()

    surface._click_track_row = click_row
    clicks = []

    def click(ctrl, **kw):
        clicks.append(surface._element_name(ctrl))
        audio.media_state = EXACT()
        return True

    surface._click_control = click
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert landed.title == "Paper Lanterns"
    assert clicks


def test_direct_activation_wrong_version_still_refused():
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    elements = [
        FakeElement(
            "Paper Lanterns (Sped Up) by The Alder Society",
            "ListItem", Rect(300, 260, 700, 48)),
        FakeElement("Paper Lanterns", "Text",
                    Rect(300, 320, 300, 30)),
    ]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    surface._click_track_row = (
        lambda query, **kw: (_ for _ in ()).throw(
            TimeoutError()))
    clicks = []
    surface._click_control = (
        lambda ctrl, **kw: clicks.append(ctrl) or True)
    assert surface._search_page_exact_recovery(
        audio, QUERY, set()) is None
    assert clicks == []


def test_vision_gate_empty_raise_after_proof_proceeds():
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)

    class BoomLoop:
        def verify_before(self, expect, candidates, **ctx):
            raise TimeoutError()

    surface._vision_loop = BoomLoop()
    expect = Expectation(
        action="click", label="Paper Lanterns",
        kind="track", consequential=True, after_proof=True)
    assert surface._vision_gate_before(expect, []) is None
    assert "TimeoutError" in surface.last_vision_evidence


def test_vision_gate_empty_raise_without_proof_refuses():
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)

    class BoomLoop:
        def verify_before(self, expect, candidates, **ctx):
            raise queue.Empty()

    surface._vision_loop = BoomLoop()
    expect = Expectation(
        action="click", label="Paper Lanterns",
        kind="track", consequential=True, after_proof=False)
    decision = surface._vision_gate_before(expect, [])
    assert decision is not None and not decision.ok
    assert "Empty" in decision.reason


def test_click_control_gate_crash_still_activates():
    # Consequential click whose vision gate raises empty:
    # with after-state proof the invoke still lands.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)

    class BoomLoop:
        def verify_before(self, expect, candidates, **ctx):
            raise TimeoutError()

    surface._vision_loop = BoomLoop()
    ctrl = PLAY()
    assert surface._click_control(
        ctrl, prefer_invoke=True, consequential=True,
        after_proof=True, expect_kind="track",
        expect_label=surface._element_name(ctrl))
    assert ctrl.invoked


def test_pointer_guard_crash_still_activates():
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)

    def boom_guard(**kw):
        raise TimeoutError()

    surface._pointer_guard_factory = boom_guard
    ctrl = PLAY()
    assert surface._click_control(
        ctrl, prefer_invoke=True, consequential=False)
    assert ctrl.invoked
    assert "TimeoutError" in surface.last_vision_evidence


def test_recovery_note_names_exception_type():
    # Every route fails: the honest note must name types,
    # never "raised: ;".
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, [PLAY(), ROW()]))
    surface._click_track_row = (
        lambda query, **kw: (_ for _ in ()).throw(
            TimeoutError()))
    surface._click_control = (
        lambda ctrl, **kw: (_ for _ in ()).throw(
            queue.Empty()))
    assert surface._search_page_exact_recovery(
        audio, QUERY, set()) is None
    note = surface._spotify_search_recovery_note
    assert "TimeoutError" in note
    assert "Empty" in note
    assert "raised: ;" not in note
    assert "raised:  " not in note


class NoPatternInterfaceError(Exception):
    """Bare, empty-message, like pywinauto's."""


class PatternlessElement(FakeElement):
    @property
    def iface_selection_item(self):
        raise NoPatternInterfaceError()

    @property
    def iface_value(self):
        raise NoPatternInterfaceError()

    @property
    def iface_legacy(self):
        raise NoPatternInterfaceError()


def test_patternless_element_selected_is_false_not_raise():
    ctrl = PatternlessElement("Some Row", "ListItem")
    assert DesktopSurface._element_selected(ctrl) is False


def test_patternless_search_box_value_empty_not_raise():
    box = PatternlessElement("Search", "Edit")
    assert DesktopSurface._search_box_value(box) == ""


def test_has_pattern_patternless_is_false():
    from friday.windows.real_backends import _has_pattern
    ctrl = PatternlessElement("Some Row", "ListItem")
    assert _has_pattern(ctrl, "SelectionItem") is False
    assert _has_pattern(ctrl, "Value") is False


def test_patternless_exact_rows_activate_via_real_click():
    # The overlay77 shape end to end: exact rows whose UIA
    # pattern properties raise bare, real vision-candidate
    # construction and real _click_control invoke.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    play = PatternlessElement(
        "Play Paper Lanterns by The Alder Society",
        "Button", Rect(300, 200, 60, 40))
    row = PatternlessElement(
        "Paper Lanterns The Alder Society Copper Vale",
        "ListItem", Rect(300, 260, 700, 48))
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, [play, row]))
    orig_invoke = play.invoke

    def invoke():
        orig_invoke()
        audio.media_state = EXACT()

    play.invoke = invoke
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert landed.title == "Paper Lanterns"

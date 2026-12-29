"""Overlay74 holdouts: late-landing acceptance + overlay close.

Generalised from overlay73 PC smoke: installer green, smoke
3 PASS / 1 UNVERIFIED -- pause/resume/volume passed, next
errored "not verified" (skips=3 version_skips=3 queue_jump=1)
yet a genuinely different track was in fact playing and
advancing, with the quick-search overlay still open over it.
The end state was achieved; self-verification timing and
overlay-close guarantees failed.  These holdouts pin:
acceptance of a different-base track playing+advancing when
it lands after an escape's verify window / during overlay
close, rejection of same-base / ad / episode / paused /
frozen-stale late landings, and guaranteed overlay close on
success, error, exception and volume-after paths.
Songs, artists and albums here are unseen.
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
    def __init__(self, name, role="Text", rect=None,
                 selected=False):
        self.element_info = _Info(name, role, rect or Rect())
        self.is_selected = selected


class FakeAudio:
    def __init__(self, media_state, on_next=None):
        self.media_state = media_state
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        if action == "next" and self.on_next:
            self.on_next()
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
    surface._test_now = now
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._click_ad_skip_if_offered = (
        lambda deadline=None: False)
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground"))
    surface._spotify_foreground_state = "foreground"
    surface._vision_trigger_ambiguity = lambda **kw: None
    surface._vision_after_skip = lambda *a, **kw: True
    surface._spotify_rect_tuple = lambda: (0, 0, 1500, 950)
    surface._foreground_media_final = (
        lambda media_, action: "; media window foreground")
    surface.keys = []
    surface.typed = []
    surface.press_key = lambda key: surface.keys.append(key)
    surface.type_text = (
        lambda element, text: surface.typed.append(text))
    surface.closed = []

    def close(deadline=None):
        surface.closed.append(True)
        surface._spotify_quick_search_open = False
        return True

    surface._close_quick_search_overlay = close
    return surface


def overlay_elements(rows):
    elements = [
        FakeElement("", "Edit", Rect(400, 100, 600, 40)),
        FakeElement("Shift+Enter Play", "Text",
                    Rect(400, 148, 200, 20)),
    ]
    for i, (title, subtitle) in enumerate(rows):
        y = 200 + i * 80
        elements.append(FakeElement(
            title, "Text", Rect(420, y, 320, 24)))
        elements.append(FakeElement(
            subtitle, "Text", Rect(420, y + 26, 320, 20)))
    return elements


BEFORE = lambda: media(  # noqa: E731
    "Harbour Lights", "Mina Solace",
    album="Tide Tables", pos=90.0, dur=240.0)
DIFFERENT = lambda **kw: media(  # noqa: E731
    "Winter Cartography", "Mina Solace",
    album="Tide Tables", pos=2.0, dur=198.0, **kw)


def test_quick_escape_late_landing_after_overlay_close():
    # Shift+Enter starts the track, but identity only
    # surfaces once the overlay close settles the app --
    # after the escape's own verify window.  Different-base
    # playing+advancing then is the end state, accepted.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    elements = overlay_elements([
        ("Harbour Lights", "Song • Mina Solace"),
        ("Winter Cartography", "Song • Mina Solace")])
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    orig_close = surface._close_quick_search_overlay

    def close(deadline=None):
        audio.media_state = DIFFERENT()
        return orig_close(deadline)

    surface._close_quick_search_overlay = close
    landed, note = surface._spotify_quick_search_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is not None
    assert landed.title == "Winter Cartography"
    assert "late landing" in note
    assert surface.closed == [True]
    assert surface._spotify_quick_search_open is False


def test_quick_escape_highlight_exception_closes_overlay():
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    elements = overlay_elements([
        ("Harbour Lights", "Song • Mina Solace"),
        ("Winter Cartography", "Song • Mina Solace")])
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))

    def press(key):
        surface.keys.append(key)
        if key == "Down":
            raise RuntimeError("focus lost")

    surface.press_key = press
    landed, note = surface._spotify_quick_search_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is None
    assert "highlight failed" in note
    assert "shift+enter" not in surface.keys
    assert surface.closed == [True]


def _version_queue_surface(landed_on_close):
    """Next presses land same-base versions; the escape
    opens the overlay, fails to verify, and whatever
    ``landed_on_close`` names is playing once the overlay
    close settles the surface."""
    counter = [0]

    def on_next():
        counter[0] += 1
        audio.media_state = media(
            "Harbour Lights (Sped Up)", "Mina Solace",
            album=f"Reissue {counter[0]}", pos=1.0, dur=180.0)

    audio = FakeAudio(BEFORE(), on_next=on_next)
    surface = make_surface(audio)

    def queue_jump(*a, **kw):
        surface._spotify_quick_search_open = True
        return None, "quick-context landed status=unchanged"

    surface._spotify_queue_jump = queue_jump
    orig_close = surface._close_quick_search_overlay

    def close(deadline=None):
        if landed_on_close is not None:
            audio.media_state = landed_on_close
        return orig_close(deadline)

    surface._close_quick_search_overlay = close
    return audio, surface


def test_next_late_different_track_accepted_after_escape():
    _audio, surface = _version_queue_surface(DIFFERENT())
    out = surface.media_control("next")
    assert "Winter Cartography" in out
    assert "late read-back after escape" in out
    assert "overlay closed" in out
    assert surface._spotify_quick_search_open is False


@pytest.mark.parametrize("landed", [
    # Same-base version, however it is labelled.
    media("Harbour Lights - Karaoke Version", "Studio Choir",
          album="Singalong", pos=2.0, dur=230.0),
    # Advertisement landing.
    media("Advertisement", "Spotify", album="",
          pos=2.0, dur=30.0),
    # Episode / non-track landing.
    media("Winter Cartography", "Mina Solace",
          album="Tide Tables", pos=2.0, dur=198.0,
          playback_type="video"),
    # Different track, but paused (resume nudge refused).
    DIFFERENT(playing=False),
])
def test_next_late_landing_rejected_when_not_genuine(landed):
    _audio, surface = _version_queue_surface(landed)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    # Honest error, and the overlay was still closed.
    assert "could not be verified" in str(excinfo.value)
    assert surface.closed == [True]
    assert surface._spotify_quick_search_open is False


def test_next_late_frozen_position_rejected_as_stale():
    audio, surface = _version_queue_surface(DIFFERENT())
    # Playing flag set, timeline never advances: stale
    # read-back, never advancing proof.
    audio.advance = lambda seconds: None
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("next")
    assert surface.closed == [True]


def test_evidence_post_close_contradiction_is_honest_error():
    # Next lands a different track, but closing the overlay
    # disturbs playback back onto the old song paused:
    # evidence must not claim the landing over that.
    audio = FakeAudio(BEFORE())
    audio.on_next = lambda: setattr(
        audio, "media_state", DIFFERENT())
    surface = make_surface(audio)
    surface._spotify_quick_search_open = True
    orig_close = surface._close_quick_search_overlay

    def close(deadline=None):
        audio.media_state = media(
            "Harbour Lights", "Mina Solace", pos=90.0,
            dur=240.0, playing=False)
        return orig_close(deadline)

    surface._close_quick_search_overlay = close
    # Direct skip: media_control now closes a leftover
    # overlay before transport (overlay75), so the
    # post-landing close contradiction is pinned here.
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface._media_skip(audio, "next", BEFORE())
    assert "disturbed by overlay close" in str(excinfo.value)


def test_volume_after_detects_and_closes_leftover_overlay():
    # Flag lost (fresh surface / earlier error): volume,
    # the command after the media command, detects the
    # leftover overlay from its hints and closes it.
    audio = FakeAudio(media(
        "Winter Cartography", "Mina Solace",
        album="Tide Tables", pos=30.0, dur=198.0))
    audio.volume_control = (
        lambda action, value="": "volume 45%")
    surface = make_surface(audio)
    surface._close_quick_search_overlay = (
        DesktopSurface._close_quick_search_overlay
        .__get__(surface))
    surface._spotify_quick_search_open = False
    surface._spotify_window_candidates = lambda: [object()]
    state = {"open": True}
    hints = [
        FakeElement("", "Edit", Rect(400, 100, 600, 40)),
        FakeElement("Shift+Enter Play", "Text",
                    Rect(400, 148, 200, 20)),
        FakeElement("Enter Open", "Text",
                    Rect(620, 148, 200, 20)),
        FakeElement("Navigate", "Text",
                    Rect(840, 148, 200, 20)),
    ]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (
            None, hints if state["open"] else []))

    def press(key):
        surface.keys.append(key)
        if key == "Escape":
            state["open"] = False

    surface.press_key = press
    out = surface.volume_control("set", "45")
    assert "volume 45%" in out
    assert "overlay closed" in out
    assert state["open"] is False
    assert surface._spotify_quick_search_open is False


def test_close_ladder_never_toggles_unknown_overlay():
    # Truncated scan, no hints: state unknown.  Overlay75:
    # toggle is a late rung only, after Escape and
    # focus-Escape failed to verify closed while our flag
    # says we opened it; it must never claim closed on an
    # unknown rescan.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    surface._close_quick_search_overlay = (
        DesktopSurface._close_quick_search_overlay
        .__get__(surface))
    surface._spotify_quick_search_open = True

    def elements(deadline=None, cap=2000):
        surface._spotify_last_scan_truncated = True
        return None, []

    surface._spotify_elements = elements
    assert surface._close_quick_search_overlay() is False
    assert surface.keys[:2] == ["Escape", "Escape"]
    assert surface.keys == ["Escape", "Escape", "ctrl+k", "Escape", "Escape", "ctrl+k"] or surface.keys[:3] == ["Escape", "Escape", "ctrl+k"]
    assert surface._spotify_quick_search_open is True


def test_close_ladder_second_pass_recovers():
    # First ladder pass is ignored by the app; the second
    # pass toggle closes it.  One ignored Escape must not
    # end recovery.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    surface._close_quick_search_overlay = (
        DesktopSurface._close_quick_search_overlay
        .__get__(surface))
    surface._spotify_quick_search_open = True
    state = {"open": True, "toggles": 0}
    hints = [
        FakeElement("", "Edit", Rect(400, 100, 600, 40)),
        FakeElement("Shift+Enter Play", "Text",
                    Rect(400, 148, 200, 20)),
    ]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (
            None, hints if state["open"] else []))
    surface._pointer_click_at = lambda x, y: None

    def press(key):
        surface.keys.append(key)
        if key == "ctrl+k":
            state["toggles"] += 1
            if state["toggles"] >= 2:
                state["open"] = False

    surface.press_key = press
    assert surface._close_quick_search_overlay() is True
    assert state["toggles"] == 2
    assert surface._spotify_quick_search_open is False

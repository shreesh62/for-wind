"""Overlay72 holdouts: media-next advertisement-landing escape.

Generalised from smoke 20261222-195309 T03: next landed a
same-song version, then a placeholder advertisement, and
the honest error read skips=2 version_skips=1 queue_jump=0
-- the ad cleared onto another version and the skip loop
broke instead of continuing the escape, so the bounded
queue/context jump never engaged.  Songs, artists, albums
and advertisers here appear nowhere in the implementation.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="First Pressing", pos=40.0,
          dur=214.0, playing=True):
    return MediaState(title, artist, playing, "Spotify.exe",
                      position_s=pos, duration_s=dur,
                      album=album)


def placeholder_ad(pos=1.0, dur=30.0):
    # Advertisement insertion reporting a dash title and no
    # artist while the app UI shows the advertiser.
    return media("—", "", album="", pos=pos, dur=dur)


class FakeAudio:
    def __init__(self, media_state, on_next=None):
        self.media_state = media_state
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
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
    return surface


def queue_audio(start, queue):
    audio = FakeAudio(start)
    audio.on_next = lambda: setattr(
        audio, "media_state",
        queue.pop(0) if queue else audio.media_state)
    return audio


def test_version_ad_version_keeps_escaping():
    # The smoke sequence, generalised: version landing,
    # placeholder advertisement, same-song version after
    # the ad, then a genuinely different track.  The
    # version after the ad is counted and skipped past,
    # not treated as the end of the skip.
    audio = queue_audio(
        media("Paper Lanterns", "The Alder Society",
              album="Harbour Sessions", pos=157.0,
              dur=266.0),
        [media("Paper Lanterns", "The Alder Society",
               album="Reissue", pos=1.0, dur=266.0),
         placeholder_ad(),
         media("Paper Lanterns", "The Alder Society",
               album="Reissue", pos=1.0, dur=266.0),
         media("Harbour Lights", "June Cartographer",
               pos=1.0, dur=200.0)])
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert "version_skips=2" in out
    assert "queue_jump=0" in out


def test_ad_then_versions_engages_context_escape():
    # Advertisement first, then version after version: the
    # post-ad version counts toward the escape threshold,
    # so the bounded queue/context jump engages instead of
    # blind pressing to the cap.
    audio = queue_audio(
        media("Paper Lanterns", "The Alder Society",
              album="Harbour Sessions", pos=90.0,
              dur=266.0),
        [placeholder_ad(),
         media("Paper Lanterns", "The Alder Society",
               album="Reissue", pos=1.0, dur=266.0),
         media("Paper Lanterns - Acoustic",
               "The Alder Society", album="Sessions",
               pos=1.0, dur=240.0),
         media("Paper Lanterns", "Various Artists",
               album="Covers", pos=1.0, dur=250.0)])
    surface = make_surface(audio)
    jumped = media("Harbour Lights", "June Cartographer",
                   pos=1.0, dur=200.0)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (jumped, "queue row"))
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert "version_skips=3" in out
    assert "queue_jump=1" in out


def test_insertion_fragment_after_ad_skipped_past():
    audio = queue_audio(
        media("Paper Lanterns", "The Alder Society",
              pos=90.0, dur=266.0),
        [placeholder_ad(),
         media("Wherever the road bends.", "Northbeam",
               album="", pos=1.0, dur=30.0),
         media("Harbour Lights", "June Cartographer",
               pos=1.0, dur=200.0)])
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    out = surface.media_control("next")
    assert "Harbour Lights" in out


def test_still_ad_after_waits_forces_context_escape():
    # The advertisement never clears through its bounded
    # waits (offered skip refused, timeline runs past its
    # length): pressing next into it again is not progress,
    # so one bounded context phase engages below the
    # version threshold before any honest error.
    audio = queue_audio(
        media("Paper Lanterns", "The Alder Society",
              pos=90.0, dur=266.0),
        [placeholder_ad(pos=28.0, dur=30.0)])
    surface = make_surface(audio)
    jumped = media("Harbour Lights", "June Cartographer",
                   pos=1.0, dur=200.0)
    phases = []

    def jump(*a, **kw):
        phases.append(kw.get("phase", 0))
        # A verified context jump leaves the jumped track as
        # the session state, not the placeholder behind it.
        audio.media_state = jumped
        return jumped, "search context"

    surface._spotify_queue_jump = jump
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert "queue_jump=1" in out
    assert phases == [0]


def test_still_ad_and_escape_fails_honest_error():
    audio = queue_audio(
        media("Paper Lanterns", "The Alder Society",
              pos=90.0, dur=266.0),
        [placeholder_ad(pos=28.0, dur=30.0)])
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    assert "queue_jump=1" in str(excinfo.value)


def test_placeholder_pod_ads_are_distinct_episodes():
    # Two placeholder advertisements in a pod share one
    # identity; the timeline restart/duration change marks
    # the second as a new episode, so it gets its own
    # offered-skip attempt and counts against the bound.
    audio = queue_audio(
        placeholder_ad(pos=25.0, dur=30.0),
        [placeholder_ad(pos=1.0, dur=15.0),
         media("Harbour Lights", "June Cartographer",
               pos=1.0, dur=200.0)])
    surface = make_surface(audio)
    surface._spotify_ad_episodes = 0
    surface._spotify_deadline_extended = None
    result = surface._wait_out_ad(
        audio, "", audio.media_state,
        surface._clock() + 75.0)
    assert result is None  # ad cleared; caller verifies
    assert surface._spotify_ad_episodes == 2
    assert audio.actions.count("next") == 2
    assert audio.media_state.title == "Harbour Lights"


def test_single_placeholder_ad_not_recounted_while_playing():
    # One advertisement playing through (skip refused)
    # stays one episode however many polls see it.
    track = media("Harbour Lights", "June Cartographer",
                  pos=1.0, dur=200.0)
    audio = FakeAudio(placeholder_ad(pos=5.0, dur=30.0))
    real_now = audio.now_playing

    def now_playing(prefer_app=""):
        m = real_now(prefer_app)
        if m.title == "—" and m.position_s >= m.duration_s:
            audio.media_state = track
            return track
        return m

    audio.now_playing = now_playing
    surface = make_surface(audio)
    surface._spotify_ad_episodes = 0
    surface._spotify_deadline_extended = None
    result = surface._wait_out_ad(
        audio, "", audio.media_state,
        surface._clock() + 75.0)
    assert result is None
    assert surface._spotify_ad_episodes == 1
    assert audio.actions.count("next") == 1


def test_transient_change_settling_on_version_keeps_escaping():
    # First read-back after the press shows a transient
    # different identity; verification settles on a
    # same-song version.  That is a version landing, not
    # a dead end.
    version = media("Paper Lanterns", "The Alder Society",
                    album="Reissue", pos=1.0, dur=266.0)
    different = media("Harbour Lights", "June Cartographer",
                      pos=1.0, dur=200.0)
    audio = queue_audio(
        media("Paper Lanterns", "The Alder Society",
              album="Harbour Sessions", pos=90.0,
              dur=266.0),
        [version, different])
    reads = {"n": 0}
    real_now = audio.now_playing

    def now_playing(prefer_app=""):
        m = real_now(prefer_app)
        if audio.actions.count("next") == 1 and \
                m is version:
            reads["n"] += 1
            if reads["n"] == 1:
                return media("Station Ident", "Northbeam",
                             album="Idents", pos=1.0,
                             dur=180.0)
        return m

    audio.now_playing = now_playing
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert "version_skips=1" in out

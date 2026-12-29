"""Overlay37 holdouts: genuine-track anchor across
advertisement/short-fragment transitions, exact-play
strategy-starvation recovery, media crop freshness.

Generalised from smoke 20261222-040916: exact play died
inside quick search (truncated scan ate the whole budget,
same-base version left paused near its end); next pressed
during an advertisement landed on the full version of the
song before the ad and was claimed done; the final crop
showed the earlier paused version while the session
reported the genuine track playing.  Songs, artists,
advertisers and qualifiers here appear nowhere in the
implementation.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="First Pressing", pos=40.0,
          dur=214.0, playing=True):
    return MediaState(title, artist, playing, "Spotify.exe",
                      position_s=pos, duration_s=dur,
                      album=album)


def state(title, artist, album="First Pressing", pos=2.0,
          dur=214.0, playing=True, **kw):
    base = {"title": title, "artist": artist,
            "playing": playing, "paused": not playing,
            "position_s": pos, "duration_s": dur,
            "album": album, "subtitle": "",
            "playback_type": "music", "source": "Spotify.exe"}
    base.update(kw)
    return base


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
    return surface


# ------------------------------------------------- insertion shape
@pytest.mark.parametrize("item,insertion", [
    # Advertisement slogan, advertiser as artist, no album.
    (media("Wherever you roam.", "Northbeam", album="",
           pos=5.0, dur=30.0), True),
    (media("Northbeam", "Northbeam", album="", pos=5.0,
           dur=30.0), True),
    # Genuine short interlude carries its album.
    (media("Rain Interlude", "The Marigolds", pos=2.0,
           dur=38.0), False),
    # Short version fragment with album is a genuine track
    # identity (same-base rules judge it, not insertion).
    (media("Amber Static", "The Ferns", pos=2.0,
           dur=13.0), False),
    # Long track without album metadata is still a track.
    (media("Winter Apiary", "The Ferns", album="",
           pos=40.0, dur=200.0), False),
    # Unknown duration, no album: not proven insertion.
    (media("Winter Apiary", "The Ferns", album="",
           pos=40.0, dur=None), False),
])
def test_insertion_like_classification(item, insertion):
    assert DesktopSurface._media_insertion_like(item) \
        is insertion
    assert DesktopSurface._media_genuine_track(item) \
        is not insertion


def test_harness_next_rejects_short_fragment_landing():
    before = state("Amber Static", "The Ferns", pos=90.0)
    frag = state("Wherever you roam.", "Northbeam",
                 album="", pos=1.0, dur=30.0)
    frag2 = dict(frag, position_s=4.0)
    check = harness.media_next_check(
        "next", before, frag, frag2)
    assert check.ok is False
    assert "non-track" in check.evidence


# ------------------------------------------- anchor across insertion
def test_next_during_ad_measured_from_last_genuine():
    # Genuine short version, then an advertisement, then
    # next: landing the full version of the same song is
    # not the next track; skipping continues to a genuinely
    # different song.
    queue = [
        media("Amber Static", "The Ferns", pos=1.0,
              dur=240.0),
        media("Winter Apiary", "The Ferns", pos=1.0,
              dur=200.0),
    ]
    audio = FakeAudio(
        media("Amber Static", "The Ferns",
              album="Concert Songs", pos=2.0, dur=13.0),
        on_next=lambda: setattr(
            audio, "media_state", queue.pop(0)))
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    # Prime the genuine anchor, then the ad starts.
    surface._safe_now_playing(audio)
    audio.media_state = media(
        "Wherever you roam.", "Northbeam", album="",
        pos=5.0, dur=30.0)
    out = surface.media_control("next")
    assert "Winter Apiary" in out
    assert audio.actions.count("next") == 2
    assert "version_skips=1" in out


def test_next_during_ad_same_base_only_honest_error():
    audio = FakeAudio(
        media("Amber Static (The Ferns) - Sped Up Version",
              "Various Artists", album="Versions",
              pos=190.0, dur=195.0, playing=False),
        on_next=lambda: setattr(
            audio, "media_state",
            media("Amber Static", "The Ferns", pos=1.0,
                  dur=240.0)))
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    surface._safe_now_playing(audio)
    audio.media_state = media(
        "Northbeam", "Northbeam", album="", pos=17.0,
        dur=30.0, playing=False)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("next")


def test_next_during_ad_without_anchor_unverified():
    audio = FakeAudio(
        media("Wherever you roam.", "Northbeam", album="",
              pos=5.0, dur=30.0),
        on_next=lambda: setattr(
            audio, "media_state",
            media("Winter Apiary", "The Ferns", pos=1.0,
                  dur=200.0)))
    surface = make_surface(audio)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    assert "unverified" in str(excinfo.value)
    assert audio.actions.count("next") == 1


def test_next_landing_insertion_fragment_skips_past():
    queue = [
        media("Wherever you roam.", "Northbeam", album="",
              pos=1.0, dur=30.0),
        media("Copper Skyline - Club Remix", "DJ Parcel",
              album="Remix Pack", pos=1.0, dur=190.0),
        media("Winter Apiary", "The Ferns", pos=1.0,
              dur=200.0),
    ]
    audio = FakeAudio(
        media("Copper Skyline", "The Marigolds", pos=90.0),
        on_next=lambda: setattr(
            audio, "media_state", queue.pop(0)))
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    out = surface.media_control("next")
    # Fragment skipped, then the anchor song's own version
    # is still not next, then a different song lands.
    assert "Winter Apiary" in out
    assert audio.actions.count("next") == 3


# --------------------------------------------- exact-play recovery
def test_exact_play_strategy_starvation_extension():
    # First strategy's scan overruns the whole budget with
    # no candidate attempted (same-base version paused near
    # its end is the starting state); later strategies must
    # still get a bounded slice and can succeed.
    audio = FakeAudio(media(
        "Amber Static (The Ferns) - Sped Up Version",
        "Various Artists", album="Versions", pos=192.0,
        dur=195.0, playing=False))
    surface = make_surface(audio)
    surface._spotify_budget_s = 10.0
    surface._windows = lambda: []
    calls = []

    def slow_navigate(query, deadline=None):
        calls.append("slow")
        surface._test_now[0] += 12.0
        raise SurfaceUnavailable("scan truncated")

    def good_navigate(query, deadline=None):
        calls.append("good")

    surface._spotify_navigate_search_uri = slow_navigate
    surface._spotify_navigate_ctrl_k = good_navigate
    surface.press_key = lambda key: "pressed"
    surface._click_track_row = (
        lambda query, **kw: (
            "row", "Amber Static by The Ferns 4:00"))
    exact = media("Amber Static", "The Ferns", pos=1.0,
                  dur=240.0)
    surface._poll_spotify_playback = (
        lambda audio_, query, **kw: exact)
    out = surface._spotify_search_play_inner(
        audio, "Amber Static by The Ferns")
    assert "Amber Static" in out
    assert calls == ["slow", "good"]


def test_exact_play_all_strategies_starved_honest_bounded():
    audio = FakeAudio(media(
        "Amber Static (The Ferns) - Sped Up Version",
        "Various Artists", album="Versions", pos=192.0,
        dur=195.0, playing=False))
    surface = make_surface(audio)
    surface._spotify_budget_s = 10.0
    surface._windows = lambda: []
    calls = []

    def slow_navigate(query, deadline=None):
        calls.append(1)
        surface._test_now[0] += 12.0
        raise SurfaceUnavailable("scan truncated")

    surface._spotify_navigate_search_uri = slow_navigate
    surface._spotify_navigate_ctrl_k = slow_navigate
    surface._spotify_navigate_search_box = slow_navigate
    surface._spotify_navigate_search_flat = slow_navigate
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface._spotify_search_play_inner(
            audio, "Amber Static by The Ferns")
    text = str(excinfo.value)
    assert "candidate_attempts=0" in text
    assert "strategies=" in text
    # Bounded: every strategy tried once, extensions capped.
    assert len(calls) == 4
    assert surface._test_now[0] <= 60.0


# --------------------------------------------------- crop freshness
def test_media_crop_mismatch_stale_version_band():
    genuine = state("Amber Static", "The Ferns", pos=57.0,
                    dur=240.0)
    band = ("Amber Static (The Ferns) - Sped Up Version "
            "Various Artists 3:12 3:15")
    reason = harness.media_crop_mismatch(band, genuine)
    assert reason == (
        "crop shows version qualifier ['sped'] absent from "
        "structured title 'Amber Static'")


def test_media_crop_mismatch_legit_band():
    genuine = state("Amber Static", "The Ferns", pos=57.0,
                    dur=240.0)
    assert harness.media_crop_mismatch(
        "Amber Static The Ferns 0:57 4:00", genuine) == ""
    # Requested version itself: qualifier is in the title.
    version = state("Amber Static - Sped Up Version",
                    "Various Artists", pos=57.0, dur=195.0)
    assert harness.media_crop_mismatch(
        "Amber Static - Sped Up Version Various Artists "
        "0:57 3:15", version) == ""


def test_media_crop_mismatch_wrong_title_and_timeline():
    genuine = state("Winter Apiary", "The Ferns", pos=10.0,
                    dur=200.0)
    assert harness.media_crop_mismatch(
        "Copper Skyline The Marigolds 0:10 3:20", genuine)
    assert harness.media_crop_mismatch(
        "Winter Apiary The Ferns 2:40 5:10", genuine)
    assert harness.media_crop_mismatch("", genuine)


def test_near_duplicate_crop_identity_change_only():
    full = bytes([100] * 32 * 18).hex()
    band = bytes([50] * 64 * 8).hex()
    records = [{
        "name": "T02-spotify-playing",
        "target_crop_signature": full,
        "target_crop_band_signature": band,
        "media_key_at_capture": "Old|Artist|False",
    }]
    # Same pixels, identity changed: stale.
    assert harness.near_duplicate_crop(
        records, "T03-spotify-controls", full, band,
        "New|Artist|True") is records[0]
    # Same identity: static surface is legitimate.
    assert harness.near_duplicate_crop(
        records, "T03-spotify-controls", full, band,
        "Old|Artist|False") is None
    # Band actually repainted: not a near-duplicate.
    new_band = bytes([200] * 64 * 8).hex()
    assert harness.near_duplicate_crop(
        records, "T03-spotify-controls", full, new_band,
        "New|Artist|True") is None
    # Same task: never stale by this rule.
    assert harness.near_duplicate_crop(
        records, "T02-other", full, band,
        "New|Artist|True") is None

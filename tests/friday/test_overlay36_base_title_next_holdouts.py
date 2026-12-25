"""Overlay36 holdouts: same-base-song version rejection for
media next, in production and in the harness next check.

Generalised from smoke 20261222-035036 (next landed on a
sped-up version upload: parenthetical original artist in
the title, a compilation artist in the artist field, a
versions album -- playing and advancing, and title+artist
change alone accepted it as the next track).  Songs,
artists, qualifiers and albums here appear nowhere in the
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


# Same base song under version labelling / another artist /
# another album: never the next track, in either judge.
SAME_BASE = [
    # Parenthetical original artist + sped-up suffix,
    # compilation artist, versions album (smoke shape).
    (("Amber Static", "The Ferns"),
     ("Amber Static (The Ferns) - Sped Up Version",
      "Various Artists", "Amber Static [Slowed Down & "
      "Sped Up Versions]")),
    (("Harbor Lights", "Iona Fields"),
     ("Harbor Lights [Slowed + Reverb]", "Night Drive Club",
      "Slowed Collection")),
    (("Copper Skyline", "The Marigolds"),
     ("Copper Skyline - Club Remix", "DJ Parcel",
      "Remix Pack")),
    (("Velvet Cartographer", "Iona Fields"),
     ("Velvet Cartographer Cover", "June Hollow",
      "Covers Vol. 2")),
    (("Paper Moon Parade", "The Low Hours"),
     ("Paper Moon Parade (Live at Redwood Hall)",
      "The Low Hours", "Live Recordings")),
    (("Cinder Parade", "The Low Hours"),
     ("Cinder Parade - Karaoke Version", "Karaoke Kings",
      "Sing Along")),
    (("Winter Apiary", "The Marigolds"),
     ("Winter Apiary (Instrumental)", "Studio Ensemble",
      "Instrumentals")),
    (("Quiet Harbor", "The Larkspur Trio"),
     ("Quiet Harbor Nightcore", "Speed Society",
      "Nightcore Hits")),
    (("Cedar Signal", "Moss & Pine"),
     ("Cedar Signal (Piano Cover)", "Elsie March",
      "Piano Covers")),
    # Plain same title, different artist: a cover by
    # identity, still the same base song.
    (("Amber Road", "The Pines"),
     ("Amber Road", "Another Singer", "First Pressing")),
    (("Northbound Train", "The Ferns"),
     ("Northbound Train (feat. June Hollow)",
      "The Ferns", "Deluxe Edition")),
    (("Glass Orchard", "Iona Fields"),
     ("Glass Orchard - 2024 Remaster", "Iona Fields",
      "Anniversary Edition")),
    (("Static Bloom", "The Low Hours"),
     ("The Low Hours - Static Bloom", "The Low Hours",
      "First Pressing")),
    (("Marble Arcade", "June Hollow"),
     ("Sped Up - Marble Arcade", "Tempo Union",
      "Sped Up Songs")),
    (("Feral Honey", "Moss & Pine"),
     ("Feral Honey Acoustic Version", "Moss & Pine",
      "Acoustic Sessions")),
    (("Tidal Memory", "Elsie March"),
     ("Tidal Memory Slowed Down Version", "Various Artists",
      "Slowed Down Versions")),
]

# Genuinely different songs: similar words, a remix of a
# different base, a qualifier word that is part of the real
# title.  These must still pass as next.
DIFFERENT_BASE = [
    (("Harbor Lights", "Iona Fields"),
     ("Harbor Nights (Remix)", "DJ Parcel", "Remix Pack")),
    (("Amber Static", "The Ferns"),
     ("Amber Waves - Sped Up Version", "Various Artists",
      "Sped Up Versions")),
    (("Live Forever Young", "The Ferns"),
     ("Forever Young", "June Hollow", "First Pressing")),
    (("Paper Moon", "The Low Hours"),
     ("Paper Moon Rising (Remix)", "DJ Parcel", "Remix Pack")),
    (("Copper Skyline", "The Marigolds"),
     ("Winter Apiary", "The Marigolds", "First Pressing")),
    (("Quiet Harbor", "The Larkspur Trio"),
     ("Quiet Harbor Lights Cover", "June Hollow",
      "Covers Vol. 2")),
]


@pytest.mark.parametrize("before,after", SAME_BASE)
def test_same_base_version_is_not_next(before, after):
    b = media(before[0], before[1], pos=90.0)
    a = media(after[0], after[1], album=after[2], pos=1.0,
              dur=180.0)
    assert DesktopSurface._base_title_key(
        before[0], before[1]) == \
        DesktopSurface._base_title_key(after[0], after[1])
    assert harness.media_base_title(
        before[0], before[1]) == harness.media_base_title(
            after[0], after[1])
    assert DesktopSurface._skip_identity_changed(b, a) is False
    assert DesktopSurface._same_song_version_transition(b, a) is True
    assert DesktopSurface._version_transition_vs(b, a) is True
    check = harness.media_next_check(
        "next", state(before[0], before[1], pos=90.0),
        state(after[0], after[1], album=after[2], pos=1.0,
              dur=180.0),
        state(after[0], after[1], album=after[2], pos=4.5,
              dur=180.0))
    assert check.ok is False
    assert "same base song" in check.evidence


@pytest.mark.parametrize("before,after", DIFFERENT_BASE)
def test_different_base_is_next(before, after):
    b = media(before[0], before[1], pos=90.0)
    a = media(after[0], after[1], album=after[2], pos=1.0,
              dur=190.0)
    assert DesktopSurface._skip_identity_changed(b, a) is True
    assert not DesktopSurface._same_song_version_transition(
        b, a)
    check = harness.media_next_check(
        "next", state(before[0], before[1], pos=90.0),
        state(after[0], after[1], album=after[2], pos=1.0,
              dur=190.0),
        state(after[0], after[1], album=after[2], pos=4.5,
              dur=190.0))
    assert check.ok is True


def test_next_check_still_rejects_ad_and_episode():
    before = state("Amber Static", "The Ferns", pos=90.0)
    ad = state("Parcel Post", "Parcel Post", album="",
               pos=1.0, dur=214.0)
    ad2 = dict(ad, position_s=4.0)
    assert harness.media_next_check(
        "next", before, ad, ad2).ok is False
    episode = state("Amber Static by The Ferns", "",
                    album="Song Stories", pos=1.0, dur=2400.0)
    episode2 = dict(episode, position_s=5.0)
    assert harness.media_next_check(
        "next", before, episode, episode2).ok is False


# ------------------------------------------------------- integration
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

    return DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)


VERSIONS = [
    ("Amber Static (The Ferns) - Sped Up Version",
     "Various Artists", "Amber Static [Slowed Down & "
     "Sped Up Versions]", 150.0),
    ("Amber Static [Slowed + Reverb]", "Night Drive Club",
     "Slowed Collection", 260.0),
    ("Amber Static Cover", "June Hollow", "Covers Vol. 2",
     205.0),
    ("Amber Static - Karaoke Version", "Karaoke Kings",
     "Sing Along", 214.0),
    ("Amber Static (Live at Redwood Hall)", "The Ferns",
     "Live Recordings", 300.0),
]


def version_queue_audio(land_different_at=None):
    count = {"n": 0}

    def on_next():
        count["n"] += 1
        if land_different_at is not None and \
                count["n"] >= land_different_at:
            audio.media_state = media(
                "Winter Apiary", "The Ferns", pos=0.4,
                dur=200.0)
            return
        title, artist, album, dur = VERSIONS[
            (count["n"] - 1) % len(VERSIONS)]
        audio.media_state = media(
            title, artist, album=album, pos=0.4, dur=dur)

    audio = FakeAudio(
        media("Amber Static", "The Ferns", pos=90.0),
        on_next=on_next)
    return audio


def test_next_skips_varied_versions_to_different_song():
    audio = version_queue_audio(land_different_at=6)
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    out = surface.media_control("next")
    assert "Winter Apiary" in out
    assert "Winter Apiary" in out.split("playing:")[-1]
    assert audio.actions.count("next") == 6


def test_next_only_versions_honest_bounded_error():
    audio = version_queue_audio(land_different_at=None)
    surface = make_surface(audio)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "only versions"))
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    assert "could not be verified" in str(excinfo.value)
    # Bounded: version cap / deadline, never an endless skip.
    assert audio.actions.count("next") == 26


def test_media_key_fallback_rejects_version_landing():
    before = media("Amber Static", "The Ferns", pos=90.0)
    audio = FakeAudio(media(
        "Amber Static (The Ferns) - Sped Up Version",
        "Various Artists",
        album="Amber Static [Slowed Down & Sped Up "
              "Versions]", pos=3.0, dur=150.0))
    surface = make_surface(audio)
    surface.press_key = lambda key: None
    out = surface._media_key_fallback(
        audio, "next", before, Exception("no session"))
    assert "GSMTC verified" not in out
    assert "unverified" in out
    # A genuinely different base through the same lane is
    # still verified.
    audio.media_state = media(
        "Harbor Nights (Remix)", "DJ Parcel",
        album="Remix Pack", pos=3.0, dur=190.0)
    out = surface._media_key_fallback(
        audio, "next", before, Exception("no session"))
    assert "Harbor Nights" in out
    assert "GSMTC verified" in out


def test_symbol_titled_track_base_identity():
    # No title words: the symbol itself is the base, so a
    # real symbol-titled track is a change and the same
    # symbol again is not.
    b = media("Amber Static", "The Ferns", pos=90.0)
    a = media("\u2014", "Vela Quartet", album="", pos=10.0,
              dur=312.0)
    assert DesktopSurface._skip_identity_changed(b, a) is True
    assert DesktopSurface._skip_identity_changed(a, a) is False
    assert harness.media_next_check(
        "next", state("Amber Static", "The Ferns", pos=90.0),
        state("\u2014", "Vela Quartet", album="", pos=10.0,
              dur=312.0),
        state("\u2014", "Vela Quartet", album="", pos=13.0,
              dur=312.0)).ok is True

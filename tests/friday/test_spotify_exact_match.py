"""Spotify exact-track holdouts (PC smoke 2026-12-21 T02).

The failure: "play Yellow by Coldplay" played
"Yellow (Coldplay) - Slowed Down Version" by Various Artists
and claimed success, because candidate scoring counted word
overlap and GSMTC verification matched query words across the
title/artist boundary.

These holdouts use songs/artists/versions that appear nowhere
in the implementation: exact title+artist must win ranking,
cover/slowed/sped/remix/karaoke/tribute/live/acoustic/Various
Artists must be rejected unless requested, GSMTC title AND
artist must match, a mismatched candidate retries the next
one, and no exact candidate is an honest failure.
"""
import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


# ------------------------------------------------------------- fakes
class FakeInfo:
    def __init__(self, name, role=""):
        self.name = name
        self.control_type = role

        class Rect:
            left, top = 0, 100

            def width(self):
                return 200

            def height(self):
                return 40
        self.rectangle = Rect()


class FakeElement:
    def __init__(self, name, role="", on_click=None):
        self.element_info = FakeInfo(name, role)
        self._on_click = on_click
        self.clicked = 0

    def click_input(self):
        self.clicked += 1
        if self._on_click:
            self._on_click()

    double_click_input = click_input


class FakeWindow:
    def __init__(self):
        self.elements = []
        self.keys = []
        self.typed = []
        self.on_enter = None

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "Spotify Free"

    def set_focus(self):
        pass

    def descendants(self):
        return list(self.elements)

    def rectangle(self):
        class Rect:
            left, top = 0, 0

            def width(self):
                return 1200

            def height(self):
                return 800
        return Rect()

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys == "{ENTER}":
            if self.on_enter:
                self.on_enter()
        elif not keys.startswith("{") and "^" not in keys:
            self.typed.append(keys)


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    def __init__(self, media=None):
        self.media_state = media or MediaState(
            "Old Song", "Someone", True, "Spotify.exe")
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append((action, prefer_app))
        if action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"


def make_surface(audio, window, launched=None):
    desktop = FakeDesktop(window)
    return DesktopSurface(
        desktop_factory=lambda: desktop,
        launcher=lambda target, argument="",
        approved_target=None: (launched.append(target)
                               if launched is not None else None)
        or f"opened {target}",
        window_lister=lambda: [
            WindowInfoLite(42, "Spotify Free", 2, "spotify.exe")],
        audio=audio, sleeper=lambda s: None)


def plays(audio, title, artist):
    def _play():
        audio.media_state = MediaState(
            title, artist, True, "Spotify.exe")
    return _play


# ------------------------------------------------- ranking holdouts
def test_exact_artist_beats_wrong_versions_listed_first():
    audio = FakeAudio()
    window = FakeWindow()
    wrong = [
        FakeElement(
            "Play As It Was (Harry Styles) - Sped Up Version "
            "by Various Artists", "Button",
            on_click=plays(audio, "As It Was (Harry Styles) - "
                           "Sped Up Version", "Various Artists")),
        FakeElement(
            "Play As It Was - Karaoke Version by "
            "Karaoke All Stars", "Button",
            on_click=plays(audio, "As It Was - Karaoke Version",
                           "Karaoke All Stars")),
        FakeElement(
            "Play As It Was by Harry Styles Tribute Band",
            "Button",
            on_click=plays(audio, "As It Was",
                           "Harry Styles Tribute Band")),
        FakeElement("As It Was", "Text",
                    on_click=plays(audio, "As It Was",
                                   "Cover Artist")),
    ]
    exact = FakeElement(
        "Play As It Was by Harry Styles", "Button",
        on_click=plays(audio, "As It Was", "Harry Styles"))
    window.elements = wrong + [exact]
    surface = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "As It Was by Harry Styles")
    assert "playback playing: As It Was by Harry Styles" in out
    assert exact.clicked == 1
    assert all(el.clicked == 0 for el in wrong)


def test_only_wrong_versions_is_honest_failure_nothing_played():
    audio = FakeAudio()
    window = FakeWindow()
    wrong = [
        FakeElement(
            "Play Golden Hour - Slowed Down by JVKE", "Button",
            on_click=plays(audio, "Golden Hour - Slowed Down",
                           "JVKE")),
        FakeElement(
            "Play Golden Hour by Piano Covers", "Button",
            on_click=plays(audio, "Golden Hour", "Piano Covers")),
    ]
    window.elements = wrong
    surface = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable) as err:
        surface.media_control(
            "spotify_search_play", "Golden Hour by JVKE")
    assert "exact track could not be verified" in str(err.value)
    # No wrong candidate was clicked, and the blind Ctrl+K
    # Enter fallback did not fire over rejected results.
    assert all(el.clicked == 0 for el in wrong)
    assert audio.media_state.title == "Old Song"


def test_mismatched_candidate_retries_next_candidate():
    # The top element names the exact track but actually
    # starts a slowed recording (bare rows can lie); GSMTC
    # mismatch must move to the next distinct candidate.
    audio = FakeAudio()
    window = FakeWindow()
    first = FakeElement(
        "Play Flowers by Miley Cyrus", "Button",
        on_click=plays(audio, "Flowers - Slowed Down Version",
                       "Various Artists"))
    second = FakeElement(
        "Flowers Miley Cyrus", "ListItem",
        on_click=plays(audio, "Flowers", "Miley Cyrus"))
    window.elements = [first, second]
    surface = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Flowers by Miley Cyrus")
    assert "playback playing: Flowers by Miley Cyrus" in out
    assert first.clicked == 1
    assert second.clicked == 1


def test_wrong_track_started_by_candidate_is_paused_on_failure():
    # A bare-title candidate that turns out to be a wrong
    # version, with no exact candidate anywhere: the routine
    # fails honestly and pauses the mismatched track it
    # started instead of leaving it playing.  (No blind
    # Enter/Shift+Enter is sent on an empty dropdown any
    # more -- Enter only opens there.)
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = [
        FakeElement("What do you want to play?", "ComboBox"),
        FakeElement(
            "Play Anti-Hero", "Button",
            on_click=plays(
                audio, "Anti-Hero - Nightcore Version",
                "Nightcore Nation"))]
    surface = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable) as err:
        surface.media_control(
            "spotify_search_play", "Anti-Hero by Taylor Swift")
    message = str(err.value)
    assert "Nightcore" in message
    assert "paused the mismatched track" in message
    assert audio.media_state.playing is False
    assert ("pause", "spotify") in audio.actions


def test_requested_remix_wins_over_plain_version():
    audio = FakeAudio()
    window = FakeWindow()
    plain = FakeElement(
        "Play Midnight Drive by Neon Coast", "Button",
        on_click=plays(audio, "Midnight Drive", "Neon Coast"))
    remix = FakeElement(
        "Play Midnight Drive (Remix) by Neon Coast", "Button",
        on_click=plays(audio, "Midnight Drive - Remix",
                       "Neon Coast"))
    window.elements = [plain, remix]
    surface = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play",
        "Midnight Drive (Remix) by Neon Coast")
    assert "Midnight Drive - Remix by Neon Coast" in out
    assert remix.clicked == 1
    assert plain.clicked == 0


def test_wrong_version_already_playing_does_not_shortcut():
    audio = FakeAudio(MediaState(
        "Viva la Vida - Slowed Down Version", "Various Artists",
        True, "Spotify.exe"))
    window = FakeWindow()
    exact = FakeElement(
        "Play Viva la Vida by Coldplay", "Button",
        on_click=plays(audio, "Viva la Vida", "Coldplay"))
    window.elements = [exact]
    surface = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Viva la Vida by Coldplay")
    assert "already playing" not in out
    assert exact.clicked == 1


def test_exact_paused_track_resumes_without_search():
    audio = FakeAudio(MediaState(
        "Espresso", "Sabrina Carpenter", False, "Spotify.exe"))
    window = FakeWindow()
    launched = []
    surface = make_surface(audio, window, launched)
    out = surface.media_control(
        "spotify_search_play", "Espresso by Sabrina Carpenter")
    assert "playback playing: Espresso" in out
    assert launched == []
    assert audio.media_state.playing is True


# ------------------------------------------------ GSMTC match matrix
@pytest.mark.parametrize("title,artist,query", [
    # Same recording, benign presentation differences.
    ("Dreams - 2004 Remaster", "Fleetwood Mac",
     "Dreams by Fleetwood Mac"),
    ("Stay (with Justin Bieber)", "The Kid Laroi",
     "Stay by The Kid Laroi"),
    ("Shallow", "Lady Gaga, Bradley Cooper",
     "Shallow by Lady Gaga"),
    ("Señorita", "Shawn Mendes, Camila Cabello",
     "Senorita by Shawn Mendes"),
    ("Bad Guy", "Billie Eilish", "Bad Guy by Billie Eilish"),
    ("Hallelujah", "Jeff Buckley", "Hallelujah by Jeff"),
    ("Counting Stars", "OneRepublic",
     "Counting Stars by OneRepublic"),
    ("Song - Single Version", "Neon Coast",
     "Song by Neon Coast"),
    ("Theme (From \"Some Film\")", "Neon Coast",
     "Theme by Neon Coast"),
    # Requested versions.
    ("Drive - Acoustic", "Neon Coast",
     "Drive (Acoustic) by Neon Coast"),
    ("Drive (Live)", "Neon Coast", "Drive live by Neon Coast"),
    # A title that itself contains a version word.
    ("Live and Let Die", "Paul McCartney",
     "Live and Let Die by Paul McCartney"),
    ("Cover Me", "Bruce Springsteen",
     "Cover Me by Bruce Springsteen"),
    # Flat legacy query and bare title.
    ("Paper Planes", "M.I.A.", "Paper Planes M.I.A."),
    ("Paper Planes", "M.I.A.", "Paper Planes"),
])
def test_gsmtc_accepts_exact_track(title, artist, query):
    assert DesktopSurface._track_matches(
        MediaState(title, artist, True, "Spotify.exe"), query)


@pytest.mark.parametrize("title,artist,query", [
    ("Dreams - Slowed Down Version", "Various Artists",
     "Dreams by Fleetwood Mac"),
    ("Dreams (Fleetwood Mac) - Sped Up", "Various Artists",
     "Dreams by Fleetwood Mac"),
    ("Dreams", "Fleetwood Mac Tribute Band",
     "Dreams by Fleetwood Mac"),
    ("Dreams - Karaoke Version", "Karaoke Hits",
     "Dreams by Fleetwood Mac"),
    ("Dreams - Remix", "Fleetwood Mac",
     "Dreams by Fleetwood Mac"),
    ("Dreams - Instrumental", "Fleetwood Mac",
     "Dreams by Fleetwood Mac"),
    ("Dreams (Acoustic)", "Fleetwood Mac",
     "Dreams by Fleetwood Mac"),
    ("Dreams - Live at Wembley", "Fleetwood Mac",
     "Dreams by Fleetwood Mac"),
    ("Dreams", "The Cranberries", "Dreams by Fleetwood Mac"),
    ("Dreams Tonight", "Fleetwood Mac",
     "Dreams by Fleetwood Mac"),
    ("Stay", "Justin Bieber feat. The Kid Laroi",
     "Stay by The Kid Laroi"),
    ("Drive", "Neon Coast", "Drive (Acoustic) by Neon Coast"),
    ("Live and Let Die - Live", "Paul McCartney",
     "Live and Let Die by Paul McCartney"),
    ("Paper Planes", "Various Artists", "Paper Planes"),
    ("Paper Planes - Nightcore", "Nightcore Nation",
     "Paper Planes"),
])
def test_gsmtc_rejects_wrong_recording(title, artist, query):
    assert not DesktopSurface._track_matches(
        MediaState(title, artist, True, "Spotify.exe"), query)


def test_candidate_scores_reject_wrong_versions():
    score = DesktopSurface._track_candidate_score
    query = "Golden Hour by JVKE"
    exact = score("Play Golden Hour by JVKE", "Button", query)
    assert exact > score("Golden Hour", "Text", query) > 0
    for name in (
            "Play Golden Hour - Slowed Down by JVKE",
            "Play Golden Hour (Sped Up) by Various Artists",
            "Play Golden Hour by JVKE Karaoke",
            "Golden Hour - Remix JVKE",
            "Golden Hour Album",
            "JVKE",
            "Golden Hour by Someone Else"):
        assert score(name, "Button", query) == 0, name


# ------------------------------------------- request boundary kept
def test_desktop_routine_keeps_title_artist_boundary():
    plan = match_desktop_command(
        "play As It Was by Harry Styles on Spotify")
    assert plan is not None
    media = [s for s in plan.steps if s.action == "media"]
    assert len(media) == 1
    assert media[0].target == "spotify_search_play"
    assert media[0].text == "As It Was by Harry Styles"
    assert plan.args["artist"] == "Harry Styles"


def test_planner_spotify_uses_verified_media_step_not_enter():
    from friday.brain.planner import _plan_play
    planned = _plan_play("open spotify and play Golden Hour "
                         "by JVKE")
    assert planned is not None
    _toggle, steps, _why = planned
    assert [(s.action, s.target) for s in steps] == [
        ("open", "spotify"), ("media", "spotify_search_play")]
    assert steps[1].text == "Golden Hour by JVKE"
    assert not any(s.action in ("key", "type") for s in steps)

"""Advertisement-playback holdouts (overlay11 smoke T02).

The failure: Spotify's free-tier ad ("Listen to music, ad-free."
by Spotify, paused at 8.2s) sat between the exact-track click
and playback; the candidate was excluded as unverified and the
routine failed honestly without the track ever getting its
turn.  T03 then started from a paused ad.

These holdouts use songs, ad wordings and timings that appear
nowhere in the implementation: ad identity is app-branded promo
playback, handling is only through controls the app offers
(dismiss upsell, never purchase; resume a paused ad; one
offered skip; otherwise wait out its remaining length inside a
cap), the exact candidate is retried after the ad clears, and
success requires GSMTC exact title+artist with position
advancing.  No seek-to-end, no repeated skip hammering.
"""
import datetime

import pytest

from friday.human.pointer_layout import PointerReturn
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


class FakeInfo:
    def __init__(self, name, role=""):
        self.name = name
        self.control_type = role

        class Rect:
            left, top = 300, 200

            def width(self):
                return 240

            def height(self):
                return 44
        self.rectangle = Rect()


class FakeElement:
    def __init__(self, name, role="", on_click=None, value="",
                 pointer=None):
        self.element_info = FakeInfo(name, role)
        self._on_click = on_click
        self.value = value
        self._pointer = pointer
        self.clicked = 0

    def _activate(self):
        self.clicked += 1
        if self._pointer is not None:
            self._pointer.pos = (815, 1079)
        if self._on_click:
            self._on_click()

    def click_input(self):
        self._activate()

    double_click_input = click_input

    def invoke(self):
        self._activate()


class FakeWindow:
    def __init__(self):
        self.elements = []
        self.keys = []
        self.typed = []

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
                return 1400

            def height(self):
                return 900
        return Rect()

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys != "{ENTER}" and not keys.startswith("{") \
                and "^" not in keys:
            self.typed.append(keys)


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    """GSMTC fake with a timeline.  ``on_ad_end`` fires when a
    playing ad's position reaches its duration (the sleeper
    advances position, like real time passing)."""

    def __init__(self, media=None):
        self.media_state = media or MediaState(
            "Earlier Song", "Earlier Artist", False, "Spotify.exe")
        self.actions = []
        self.on_ad_end = None
        self.refuse_next = True
        self.refuse_play = False

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "play":
            if self.refuse_play:
                raise RuntimeError("session refused play")
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        elif action == "next" and self.refuse_next:
            raise RuntimeError("skip not available for this ad")
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds
            if media.duration_s is not None and \
                    media.position_s >= media.duration_s and \
                    self.on_ad_end is not None:
                callback, self.on_ad_end = self.on_ad_end, None
                callback()


class FakePointer:
    def __init__(self, pos=(241, 483)):
        self.pos = pos

    def guard_factory(self, **kwargs):
        return PointerReturn(
            lambda: self.pos,
            lambda p: setattr(self, "pos", tuple(p)), **kwargs)


def make_surface(audio, window, pointer=None):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=lambda target, argument="",
        approved_target=None: f"opened {target}",
        window_lister=lambda: [
            WindowInfoLite(42, "Spotify Free", 2, "spotify.exe")],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        pointer_guard_factory=(
            pointer.guard_factory if pointer else None))
    return surface, now


def search_box(pointer=None):
    return FakeElement("What do you want to play?", "ComboBox",
                       pointer=pointer)


def ad(title, position, duration, playing=False):
    return MediaState(title, "Spotify", playing, "Spotify.exe",
                      position_s=position, duration_s=duration)


def track(title, artist, position=0.4):
    return MediaState(title, artist, True, "Spotify.exe",
                      position_s=position, duration_s=214.0)


# ------------------------------------------------- ad identity
@pytest.mark.parametrize("media", [
    ad("Enjoy uninterrupted music with Premium", 3.0, 30.0),
    ad("Advertisement", 0.0, 15.0, playing=True),
    ad("Upgrade now for offline downloads", 11.0, 20.0),
    MediaState("Sponsored message", "", True, "Spotify.exe"),
    MediaState("Try Premium free for a month", "Spotify", False,
               "Spotify.exe"),
])
def test_ad_identity_app_branded_promo(media):
    assert DesktopSurface._media_ad_reason(
        media, "Some Song by Some Artist")


@pytest.mark.parametrize("media,query", [
    # Real tracks whose titles contain promo words.
    (track("Premium", "The Fray"), "Other Song by Other Artist"),
    (track("Free Fallin'", "Tom Petty"), "Other by Other"),
    (track("Listen to the Music", "The Doobie Brothers"),
     "Other by Other"),
    (track("Advertisement", "An Indie Band"), "Other by Other"),
    # The requested track itself, whatever it is called.
    (ad("Listen to music, ad-free.", 8.2, 30.0),
     "Listen to music, ad-free. by Spotify"),
    (track("Yellow", "Coldplay"), "Yellow by Coldplay"),
])
def test_real_tracks_are_not_ads(media, query):
    assert DesktopSurface._media_ad_reason(media, query) == ""


# ------------------------------------------------- ad handling
def test_paused_ad_resumed_waited_out_exact_track_plays():
    audio = FakeAudio()
    window = FakeWindow()
    pointer = FakePointer()

    def click_exact():
        # The click queues behind a paused free-tier ad.
        audio.media_state = ad(
            "Music without interruptions - go Premium",
            8.0, 20.0, playing=False)
        audio.on_ad_end = lambda: setattr(
            audio, "media_state",
            track("Midnight City", "M83"))

    exact = FakeElement("Play Midnight City by M83", "Button",
                        on_click=click_exact, pointer=pointer)
    purchase = FakeElement("Get Premium", "Button")
    window.elements = [search_box(pointer), exact, purchase]
    surface, now = make_surface(audio, window, pointer)
    out = surface.media_control(
        "spotify_search_play", "Midnight City by M83")
    assert "playback playing: Midnight City by M83" in out
    assert exact.clicked == 1  # queued track started after ad
    assert purchase.clicked == 0
    assert "play" in audio.actions  # paused ad resumed
    # One refused skip attempt, never hammered, never a seek.
    assert audio.actions.count("next") == 1
    assert pointer.pos == (241, 483)
    assert now[0] < 60.0


def test_ad_clears_to_other_track_exact_candidate_retried():
    audio = FakeAudio()
    window = FakeWindow()
    clicks = [0]

    def click_exact():
        clicks[0] += 1
        if clicks[0] == 1:
            audio.media_state = ad(
                "Advertisement", 25.0, 30.0, playing=True)
            audio.on_ad_end = lambda: setattr(
                audio, "media_state",
                track("Shuffle Playback Pick", "Random Act"))
        else:
            audio.media_state = track("Levitating", "Dua Lipa")

    exact = FakeElement("Play Levitating by Dua Lipa", "Button",
                        on_click=click_exact)
    window.elements = [search_box(), exact]
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Levitating by Dua Lipa")
    assert "playback playing: Levitating by Dua Lipa" in out
    # Same exact candidate retried after the ad, not excluded
    # as a wrong recording and not replaced by another result.
    assert exact.clicked == 2


def test_offered_skip_ad_button_used_purchase_never():
    audio = FakeAudio()
    window = FakeWindow()

    def click_exact():
        audio.media_state = ad(
            "Sponsored: try Premium free", 2.0, 30.0,
            playing=True)

    exact = FakeElement("Play As It Was by Harry Styles",
                        "Button", on_click=click_exact)
    purchase = FakeElement("primaryCta", "Button")

    def skip():
        audio.media_state = track("As It Was", "Harry Styles")
        window.elements = [search_box(), exact]

    skip_el = FakeElement("Skip ad", "Button", on_click=skip)
    window.elements = [
        search_box(), exact,
        FakeElement("Advertisement", "Text"), skip_el, purchase]
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "As It Was by Harry Styles")
    assert "playback playing: As It Was by Harry Styles" in out
    assert skip_el.clicked == 1
    assert purchase.clicked == 0
    assert "next" not in audio.actions  # offered skip sufficed


def test_two_ads_in_a_row_then_track():
    audio = FakeAudio()
    window = FakeWindow()

    def click_exact():
        audio.media_state = ad("Advertisement", 12.0, 15.0,
                               playing=True)

        def second_ad():
            audio.media_state = ad(
                "Enjoy ad-free listening with Premium",
                18.0, 20.0, playing=True)
            audio.on_ad_end = lambda: setattr(
                audio, "media_state",
                track("Heat Waves", "Glass Animals"))
        audio.on_ad_end = second_ad

    exact = FakeElement(
        "Play Heat Waves by Glass Animals", "Button",
        on_click=click_exact)
    window.elements = [search_box(), exact]
    surface, now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Heat Waves by Glass Animals")
    assert "playback playing: Heat Waves by Glass Animals" in out
    assert audio.actions.count("next") == 2  # one per ad
    assert now[0] < 60.0


def test_frozen_paused_ad_honest_bounded_failure_pointer_back():
    audio = FakeAudio()
    audio.refuse_play = True
    window = FakeWindow()
    pointer = FakePointer()

    def click_exact():
        audio.media_state = ad(
            "Listen to music, ad-free.", 8.2, 30.0,
            playing=False)

    exact = FakeElement("Play Golden Hour by JVKE", "Button",
                        on_click=click_exact, pointer=pointer)
    window.elements = [search_box(pointer), exact]
    surface, now = make_surface(audio, window, pointer)
    with pytest.raises(SurfaceUnavailable) as err:
        surface.media_control(
            "spotify_search_play", "Golden Hour by JVKE")
    message = str(err.value)
    assert "advertisement" in message.lower()
    assert "could not be verified" in message
    assert pointer.pos == (241, 483)
    assert now[0] < 90.0  # bounded, not an open-ended wait


def test_exact_track_frozen_position_not_verified():
    audio = FakeAudio()
    window = FakeWindow()

    def click_exact():
        # Right title+artist, playing flag set, but the
        # timeline never advances: stalled, not playback.
        frozen = track("Stay With Me", "Sam Smith", position=42.0)
        audio.media_state = frozen
        audio.advance = lambda seconds: None

    exact = FakeElement("Play Stay With Me by Sam Smith",
                        "Button", on_click=click_exact)
    window.elements = [search_box(), exact]
    surface, now = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "spotify_search_play", "Stay With Me by Sam Smith")
    assert now[0] < 90.0


def test_upsell_modal_over_ad_dismissed_never_purchased():
    audio = FakeAudio()
    window = FakeWindow()

    def click_exact():
        audio.media_state = ad("Advertisement", 20.0, 25.0,
                               playing=True)
        audio.on_ad_end = lambda: setattr(
            audio, "media_state",
            track("Blinding Lights", "The Weeknd"))

    exact = FakeElement(
        "Play Blinding Lights by The Weeknd", "Button",
        on_click=click_exact)
    purchase = FakeElement("primaryCta", "Button")
    modal = [FakeElement("In-App Message Modal", "Window"),
             FakeElement("Premium offer: ad-free listening, "
                         "limited time.", "Text"),
             purchase]

    def dismiss():
        window.elements = [e for e in window.elements
                           if e not in modal
                           and e is not dismiss_el]

    dismiss_el = FakeElement("tertiaryCtaDismiss", "Button",
                             on_click=dismiss)
    window.elements = modal + [dismiss_el, search_box(), exact]
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Blinding Lights by The Weeknd")
    assert "Blinding Lights by The Weeknd" in out
    assert dismiss_el.clicked >= 1
    assert purchase.clicked == 0


# ------------------------------------------------- GSMTC timeline
def test_gsmtc_timeline_position_and_duration_read():
    from friday.windows.real_backends import PycawAudioBackend

    class Props:
        title = "Some Ad"
        artist = "Spotify"

    class Info:
        playback_status = 5  # paused

    class Timeline:
        position = datetime.timedelta(seconds=8.214)
        start_time = datetime.timedelta(0)
        end_time = datetime.timedelta(seconds=30)

    class Session:
        source_app_user_model_id = "Spotify.exe"

        def try_get_media_properties_async(self):
            return Props()

        def get_playback_info(self):
            return Info()

        def get_timeline_properties(self):
            return Timeline()

    backend = PycawAudioBackend(
        endpoint=object(), media_manager=object(),
        platform="win32")
    # _run_async passes plain results through in the fake path
    # only for awaitables; patch the property read directly.
    import friday.windows.real_backends as rb
    original = rb._run_async
    rb._run_async = lambda fn, timeout=4.0: fn()
    try:
        media = backend._refresh_media(Session())
    finally:
        rb._run_async = original
    assert media.title == "Some Ad"
    assert media.playing is False
    assert media.position_s == pytest.approx(8.214)
    assert media.duration_s == pytest.approx(30.0)

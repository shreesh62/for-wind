"""PC smoke 2026-12-21 media regressions.

T02: Spotify opened but playback could not be verified
("no playback reported"; GUI wrapper error).  T03: pause/next
died with ``ValueError: a coroutine was expected, got
<_winsdk...IAsyncOperation object>``.  Volume worked.

Root causes pinned here with fakes (no test-phrase hardcoding
in the implementation; several different tracks are used):

- winsdk IAsyncOperation is awaitable, not a coroutine:
  ``asyncio.run(op)`` raises, ``await op`` inside a coroutine
  works; completed-handler-only operations bridge too.
- GSMTC read-back failures were swallowed into an empty state.
- The cached real audio backend was mistaken for an injected
  fake, disabling the media-key fallback after first use.
- Spotify track-row clicking required a unique exact-title
  element, which search results (top result + songs list)
  never provide.
"""
import asyncio
import inspect
import threading

import pytest

from friday.human.pointer_layout import PointerReturn
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState
from friday.windows.real_backends import (
    PycawAudioBackend, _run_async)
from friday.windows.uia import SurfaceUnavailable as WinUnavailable


# ------------------------------------------------- IAsyncOperation fakes
class AwaitableOperation:
    """winsdk 1.0.0b10 shape: __await__, not a coroutine."""

    def __init__(self, value):
        self._value = value

    def __await__(self):
        yield from asyncio.sleep(0).__await__()
        return self._value


class CompletedHandlerOperation:
    """Older projection shape: completed handler + get_results,
    no __await__.  Completes asynchronously on another thread,
    like WinRT."""

    def __init__(self, value, error=None):
        self._value = value
        self._error = error
        self.status = 0  # AsyncStatus.Started
        self._completed = None

    @property
    def completed(self):
        return self._completed

    @completed.setter
    def completed(self, handler):
        self._completed = handler

        def finish():
            self.status = 3 if self._error else 1
            handler(self, self.status)

        threading.Timer(0.01, finish).start()

    def get_results(self):
        if self._error:
            raise self._error
        return self._value


class AlreadyCompletedOperation:
    """Terminal before the handler is set; handler never fires."""

    status = 1  # AsyncStatus.Completed

    def __init__(self, value):
        self._value = value
        self.completed = None

    def get_results(self):
        return self._value


def test_run_async_awaits_iasyncoperation_not_coroutine():
    op = AwaitableOperation("manager")
    assert not inspect.iscoroutine(op)
    # The exact PC failure mode, for the record:
    with pytest.raises(ValueError, match="a coroutine was expected"):
        asyncio.run(AwaitableOperation("x"))
    assert _run_async(lambda: AwaitableOperation("manager")) \
        == "manager"


def test_run_async_completed_handler_bridge():
    assert _run_async(
        lambda: CompletedHandlerOperation(42)) == 42
    assert _run_async(
        lambda: AlreadyCompletedOperation("done")) == "done"
    with pytest.raises(OSError, match="winrt boom"):
        _run_async(lambda: CompletedHandlerOperation(
            None, error=OSError("winrt boom")))


def test_run_async_plain_value_and_coroutine_factory():
    assert _run_async(lambda: "plain") == "plain"

    async def coro():
        return "coroutine"

    assert _run_async(coro) == "coroutine"


def test_run_async_inside_running_loop_uses_worker_thread():
    created_on = []

    def factory():
        created_on.append(threading.current_thread().name)
        return AwaitableOperation("ok")

    async def caller():
        # Panel/voice path: a loop is already running here.
        return _run_async(factory)

    assert asyncio.run(caller()) == "ok"
    assert created_on and created_on[0] != threading.main_thread().name


def test_run_async_timeout_is_honest_not_a_hang():
    class SlowOperation:
        def __await__(self):
            yield from asyncio.sleep(30).__await__()
            return "late"

    with pytest.raises(WinUnavailable, match="timed out"):
        _run_async(SlowOperation, timeout=0.1)


# ------------------------------------------------------- GSMTC fakes
class FakeProps:
    def __init__(self, title, artist):
        self.title = title
        self.artist = artist


class FakePlaybackInfo:
    def __init__(self, status):
        self.playback_status = status


class FakeSession:
    """GSMTC session whose async methods return IAsyncOperation
    fakes and whose playback_status is the raw enum integer
    (Playing=4, Paused=5), as winsdk may stringify it."""

    def __init__(self, title="Midnight City", artist="M83",
                 playing=True, source="Spotify.exe"):
        self.title = title
        self.artist = artist
        self.playing = playing
        self.source_app_user_model_id = source
        self.actions = []
        self.refuse = False
        self.props_error = None
        self.next_track = None
        self._props_calls = 0
        self._pending_track = None
        self._pending_after = 0

    def try_get_media_properties_async(self):
        if self.props_error:
            raise self.props_error
        self._props_calls += 1
        if self._pending_track and \
                self._props_calls >= self._pending_after:
            self.title, self.artist = self._pending_track
            self._pending_track = None
        return AwaitableOperation(FakeProps(self.title, self.artist))

    def get_playback_info(self):
        return FakePlaybackInfo(4 if self.playing else 5)

    def try_play_async(self):
        self.actions.append("play")
        if not self.refuse:
            self.playing = True
        return AwaitableOperation(not self.refuse)

    def try_pause_async(self):
        self.actions.append("pause")
        if not self.refuse:
            self.playing = False
        return AwaitableOperation(not self.refuse)

    def try_skip_next_async(self):
        self.actions.append("next")
        if self.next_track and not self.refuse:
            # Track change lands a couple of polls later.
            self._pending_track = self.next_track
            self._pending_after = self._props_calls + 2
        return AwaitableOperation(not self.refuse)

    def try_skip_previous_async(self):
        self.actions.append("previous")
        return AwaitableOperation(not self.refuse)


class FakeManager:
    def __init__(self, sessions, current=None):
        self._sessions = sessions
        self._current = current

    def get_sessions(self):
        return list(self._sessions)

    def get_current_session(self):
        return self._current


def backend(session, current="same"):
    manager = FakeManager(
        [session] if session else [],
        current=session if current == "same" else current)
    return PycawAudioBackend(
        media_manager=manager, sleeper=lambda s: None,
        media_polls=6, media_poll_s=0)


def test_gsmtc_pause_resume_verified_with_enum_status():
    session = FakeSession(playing=True)
    audio = backend(session)
    media = audio.now_playing(prefer_app="spotify")
    assert (media.title, media.artist, media.playing) == \
        ("Midnight City", "M83", True)
    out = audio.media_control("pause")
    assert "playback paused: Midnight City by M83" in out
    assert session.playing is False
    out = audio.media_control("play")
    assert "playback playing: Midnight City by M83" in out


def test_gsmtc_next_waits_for_track_change():
    session = FakeSession()
    session.next_track = ("Outro", "M83")
    out = backend(session).media_control("next")
    assert "playback playing: Outro by M83" in out
    assert "unchanged" not in out


def test_gsmtc_next_unchanged_is_honest():
    # Accepted-but-unchanged is a failure, never evidence:
    # it raises with a marker so the surface retries via the
    # app transport control / media key.
    session = FakeSession()
    with pytest.raises(WinUnavailable,
                       match="track unchanged") as err:
        backend(session).media_control("next")
    assert err.value.media_unchanged is True
    assert "Midnight City" in str(err.value)


def test_gsmtc_refused_pause_raises_not_claims():
    session = FakeSession(playing=True)
    session.refuse = True
    with pytest.raises(WinUnavailable, match="still playing"):
        backend(session).media_control("pause")


def test_gsmtc_no_session_and_wrong_app():
    audio = backend(None, current=None)
    with pytest.raises(WinUnavailable, match="no media session") \
            as err:
        audio.media_control("pause")
    assert err.value.media_fallback_safe is True
    # A Chrome session is not reported as Spotify playback.
    chrome = FakeSession(source="Chrome")
    audio = backend(chrome)
    assert audio.now_playing(prefer_app="spotify").title == ""


def test_gsmtc_readback_failure_propagates():
    session = FakeSession()
    session.props_error = ValueError(
        "a coroutine was expected, got IAsyncOperation")
    with pytest.raises(WinUnavailable,
                       match="GSMTC media properties unavailable"):
        backend(session).now_playing(prefer_app="spotify")


def test_gsmtc_paused_session_without_current_is_controlled():
    session = FakeSession(playing=False)
    audio = backend(session, current=None)
    out = audio.media_control("play")
    assert "playback playing" in out


# --------------------------------------------------- Spotify GUI fakes
class FakeInfo:
    def __init__(self, name, role=""):
        self.name = name
        self.control_type = role
        self.is_password = False

        class Rect:
            left, top = 0, 100

            def width(self):
                return 200

            def height(self):
                return 40
        self.rectangle = Rect()


class FakeElement:
    # Shared with make_surface's pointer guard: a real
    # click_input moves the pointer onto the control, and
    # the guard/user-grab detection reads that landing.
    pointer_pos = [(241, 483)]

    def __init__(self, name, role="", on_click=None,
                 on_double=None):
        self.element_info = FakeInfo(name, role)
        self._on_click = on_click
        self._on_double = on_double
        self.clicked = 0
        self.double_clicked = 0

    def _land_pointer(self):
        rect = self.element_info.rectangle
        FakeElement.pointer_pos[0] = (
            rect.left + rect.width() // 2,
            rect.top + rect.height() // 2)

    def click_input(self):
        self._land_pointer()
        self.clicked += 1
        if self._on_click:
            self._on_click()

    def double_click_input(self):
        self._land_pointer()
        self.double_clicked += 1
        if self._on_double:
            self._on_double()
        elif self._on_click:
            self._on_click()


class FakeSpotifyWindow:
    def __init__(self, audio):
        self.audio = audio
        self.elements = []
        self.keys = []
        self.typed = []
        self.focused = 0
        self.on_enter = None
        self.on_shift_enter = None
        self.descendants_calls = 0
        self.elements_after_calls = 0

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "Spotify Free"

    def set_focus(self):
        self.focused += 1

    def descendants(self):
        self.descendants_calls += 1
        if self.descendants_calls <= self.elements_after_calls:
            return []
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
        if keys == "+{ENTER}":
            # Quick-search overlay: Shift+Enter plays the
            # highlighted result; plain Enter only opens it.
            if self.on_shift_enter:
                self.on_shift_enter()
        elif keys == "{ENTER}":
            if self.on_enter:
                self.on_enter()
        elif not keys.startswith("{") and "^" not in keys:
            self.typed.append(keys)


class FakeDesktop:
    """active() is broken (the PC wrapper error); the Spotify
    window is only resolvable by handle/title."""

    def __init__(self, window):
        self._window = window
        self.criteria = []
        self.broken_active = True

    def active(self):
        if not self.broken_active:
            return self._window
        raise RuntimeError(
            "Neither GUI element (wrapper) nor wrapper method "
            "'type_keys' was found")

    def window(self, handle=None, title_re=None):
        self.criteria.append(
            {"handle": handle, "title_re": title_re})
        return self._window


class FakeAudio:
    def __init__(self, media=None):
        self.media_state = media or MediaState(
            "Old Song", "Someone", True, "Spotify.exe")
        self.actions = []
        self.now_playing_error = None

    def now_playing(self, prefer_app=""):
        if self.now_playing_error:
            raise self.now_playing_error
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append((action, prefer_app))
        if action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        state = "playing" if self.media_state.playing else "paused"
        return (f"evidence: playback {state}: "
                f"{self.media_state.title} by "
                f"{self.media_state.artist}")

    def volume_control(self, action, value=""):
        return "evidence: volume 30%"


def make_surface(audio, window, launched=None):
    desktop = FakeDesktop(window)
    _pos = FakeElement.pointer_pos
    _pos[0] = (241, 483)

    def _guard_factory(**kwargs):
        # Pointer-return proof gates activation routes; the
        # VM has no measurable real pointer.
        return PointerReturn(
            lambda: _pos[0],
            lambda p: _pos.__setitem__(0, tuple(p)), **kwargs)
    surface = DesktopSurface(
        desktop_factory=lambda: desktop,
        launcher=lambda target, argument="",
        approved_target=None: (launched.append(target)
                               if launched is not None else None)
        or f"opened {target}",
        window_lister=lambda: [
            WindowInfoLite(7, "JARVIS", 1, "jarvis.exe"),
            WindowInfoLite(42, "Spotify Free", 2, "spotify.exe",
                           foreground=True)],
        audio=audio, sleeper=lambda s: None,
        pointer_guard_factory=_guard_factory)
    surface._fake_desktop = desktop
    return surface, desktop


def play_track(audio, title, artist):
    def _play():
        audio.media_state = MediaState(
            title, artist, True, "Spotify.exe")
    return _play


def test_spotify_duplicate_results_play_button_wins():
    audio = FakeAudio()
    window = FakeSpotifyWindow(audio)
    play = FakeElement(
        "Play Midnight City by M83", "Button",
        on_click=play_track(audio, "Midnight City", "M83"))
    window.elements = [
        FakeElement("Midnight City", "Text"),
        play,
        FakeElement("Midnight City", "Text"),   # duplicate row
        FakeElement("M83", "Text"),              # artist card
        FakeElement("More options for Midnight City", "Button"),
        FakeElement("Midnight City Album", "Text"),
    ]
    launched = []
    surface, desktop = make_surface(audio, window, launched)
    out = surface.media_control(
        "spotify_search_play", "Midnight City M83")
    assert "playback playing: Midnight City by M83" in out
    assert play.clicked == 1
    # Typed search first (real spaces): the spotify:search:
    # URI's percent-encoding was turned by the client into a
    # literal "Title+by+Artist" search (PC smoke T02), so the
    # URI is only a later fallback and nothing is launched
    # when typing works.
    assert launched == []
    # Resolved by handle despite active() being broken.
    assert {"handle": 42, "title_re": None} in desktop.criteria
    assert window.typed == ["Midnight City M83"]


def test_spotify_row_appears_late_and_double_click_plays():
    audio = FakeAudio()
    window = FakeSpotifyWindow(audio)
    window.elements_after_calls = 3  # results load asynchronously
    row = FakeElement(
        "Blue Suede Shoes Elvis Presley", "ListItem",
        on_double=play_track(
            audio, "Blue Suede Shoes", "Elvis Presley"))
    window.elements = [row]
    surface, _desktop = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Blue Suede Shoes Elvis Presley")
    assert "playback playing: Blue Suede Shoes" in out
    assert row.double_clicked == 1


def test_spotify_ctrl_k_fallback_types_and_shift_enters():
    audio = FakeAudio()
    window = FakeSpotifyWindow(audio)
    # Quick-search overlay exposes the exact highlighted row;
    # Shift+Enter (its advertised play key) starts it.
    window.elements = [
        FakeElement("What do you want to play?", "Edit"),
        FakeElement("Holocene Bon Iver Track", "ListItem")]

    def on_shift_enter():
        if any("Holocene" in t for t in window.typed):
            play_track(audio, "Holocene", "Bon Iver")()

    window.on_shift_enter = on_shift_enter
    surface, _desktop = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Holocene Bon Iver")
    assert "playback playing: Holocene by Bon Iver" in out
    assert any("Holocene" in t for t in window.typed)
    assert "^K" in window.keys


def test_spotify_search_box_strategy():
    audio = FakeAudio()
    window = FakeSpotifyWindow(audio)
    armed = {"search": False, "entered": False}

    def click_search():
        armed["search"] = True

    search_box = FakeElement(
        "What do you want to play?", "Edit",
        on_click=click_search)
    row = FakeElement(
        "Play Weird Fishes by Radiohead", "Button",
        on_click=play_track(audio, "Weird Fishes", "Radiohead"))
    window.elements = [search_box]

    def on_enter():
        # Ctrl+K Enter does nothing; only the search-box Enter
        # (after clicking the box and typing) shows results.
        if armed["search"] and any(
                "Weird" in t for t in window.typed):
            armed["entered"] = True
            window.elements = [search_box, row]

    window.on_enter = on_enter
    surface, _desktop = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Weird Fishes Radiohead")
    assert "playback playing: Weird Fishes by Radiohead" in out
    assert armed == {"search": True, "entered": True}
    assert row.clicked == 1


def test_spotify_matching_paused_track_is_resumed():
    audio = FakeAudio(MediaState(
        "Holocene", "Bon Iver", False, "Spotify.exe"))
    window = FakeSpotifyWindow(audio)
    surface, _desktop = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Holocene Bon Iver")
    assert "playback playing: Holocene" in out
    assert ("play", "spotify") in audio.actions


def test_spotify_gsmtc_failure_named_in_error():
    audio = FakeAudio()
    audio.now_playing_error = ValueError(
        "a coroutine was expected, got IAsyncOperation")
    window = FakeSpotifyWindow(audio)
    window.elements = []
    surface, _desktop = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable) as err:
        surface.media_control(
            "spotify_search_play", "Holocene Bon Iver")
    message = str(err.value)
    assert "GSMTC read-back failed" in message
    assert "a coroutine was expected" in message
    assert "GUI errors" in message


def test_track_candidate_scoring_rules():
    score = DesktopSurface._track_candidate_score
    query = "Midnight City M83"
    assert score("Play Midnight City by M83", "Button", query) > \
        score("Midnight City", "Text", query) > 0
    assert score("M83", "Text", query) == 0          # artist only
    assert score("Midnight City Album", "Text", query) == 0
    assert score("More options for Midnight City",
                 "Button", query) == 0
    assert score("Some Other Song", "Button", query) == 0


def test_track_matches_requires_title_and_spotify_source():
    match = DesktopSurface._track_matches
    assert match(MediaState("Yellow", "Coldplay", True,
                            "Spotify.exe"), "Yellow Coldplay")
    assert match(MediaState("Yellow - Remastered", "Coldplay",
                            True, "Spotify.exe"),
                 "Yellow Coldplay")
    assert not match(MediaState("Coldplay", "Someone", True,
                                "Spotify.exe"), "Yellow Coldplay")
    assert not match(MediaState("Yellow", "Coldplay", True,
                                "Chrome"), "Yellow Coldplay")


# ------------------------------------------- media-key fallback rules
class FailingAudio:
    def __init__(self, cause, before=None, after=None):
        self.cause = cause
        self.before = before
        self.after = after
        self.calls = 0
        self.prefer_apps = []

    def now_playing(self, prefer_app=""):
        self.calls += 1
        self.prefer_apps.append(prefer_app)
        if self.calls == 1 and self.before is not None:
            return self.before
        if self.after is not None:
            return self.after
        raise RuntimeError("GSMTC still unavailable")

    def media(self, action, prefer_app=""):
        raise self.cause

    def volume_control(self, action, value=""):
        return "evidence: volume 30%"


def surface_with_cached_real_audio(audio, window):
    """Audio NOT injected at construction (real desktop), then
    cached into the surface by first use -- the T03 setup."""
    surface, _desktop = make_surface(FakeAudio(), window)
    surface._audio = audio
    surface._audio_injected = False
    # Media keys go via SendInput on the real desktop; the fake
    # window only needs to be reachable for type_keys recording.
    surface._fake_desktop.broken_active = False
    return surface


def test_media_key_fallback_after_backend_cached():
    window = FakeSpotifyWindow(FakeAudio())
    cause = WinUnavailable("GSMTC session manager unavailable")
    cause.media_fallback_safe = True
    surface = surface_with_cached_real_audio(
        FailingAudio(cause), window)
    out = surface.media_control("pause")
    assert "media key sent: pause" in out
    assert "unverified" in out
    assert "{MEDIA_PLAY_PAUSE}" in window.keys


def test_media_key_fallback_verified_via_gsmtc():
    window = FakeSpotifyWindow(FakeAudio())
    cause = WinUnavailable("no media session found")
    cause.media_fallback_safe = True
    audio = FailingAudio(
        cause,
        before=MediaState("Song", "Artist", True, "Spotify.exe"),
        after=MediaState("Song", "Artist", False, "Spotify.exe"))
    surface = surface_with_cached_real_audio(audio, window)
    out = surface.media_control("pause")
    assert "playback paused: Song by Artist" in out
    assert "GSMTC verified" in out
    # Transport is pinned to the exact session the
    # pre-command read-back named (its source), never to a
    # hard-coded app: a paused player dropped from Windows
    # "current" must still be the resume target.
    assert "spotify.exe" in audio.prefer_apps


def test_play_pause_toggle_not_sent_blind():
    window = FakeSpotifyWindow(FakeAudio())
    cause = WinUnavailable("media session refused pause")
    surface = surface_with_cached_real_audio(
        FailingAudio(cause), window)
    with pytest.raises(SurfaceUnavailable,
                       match="toggle was not sent blind"):
        surface.media_control("pause")
    assert "{MEDIA_PLAY_PAUSE}" not in window.keys


def test_next_key_is_directional_fallback():
    # Session refused: app transport / media key are tried,
    # but with no identity change read back the skip is an
    # honest failure, never "sent, unverified" done.
    window = FakeSpotifyWindow(FakeAudio())
    surface = surface_with_cached_real_audio(
        FailingAudio(WinUnavailable("session refused")), window)
    with pytest.raises(SurfaceUnavailable,
                       match="could not be verified"):
        surface.media_control("next")
    assert "{MEDIA_NEXT}" in window.keys

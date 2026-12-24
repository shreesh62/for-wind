"""Overlay31 holdouts: resume exact paused track, same-song
queue trap stronger context escape, pointer pre-move honesty.

Generalised from smoke 20261222-000846 (resume still paused
near end-of-track; next through 14 same-song versions with
queue_jump=1, album changed, song did not; pointer moved
between baseline and end beside attribution=no-move).
Songs, artists, apps and rects here appear nowhere in the
implementation.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.pointer_layout import PointerCommandGuard
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState
from friday.windows.real_backends import PycawAudioBackend


class Rect:
    def __init__(self, left=0, top=0, width=300, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class FakeInfo:
    def __init__(self, name, role, rect):
        self.name = name
        self.control_type = role
        self.rectangle = rect


class FakeElement:
    def __init__(self, name, role="Button", on_invoke=None,
                 on_click=None, rect=None):
        self.element_info = FakeInfo(
            name, role, rect or Rect())
        self._on_invoke = on_invoke
        self._on_click = on_click
        self.methods = []

    def invoke(self):
        self.methods.append("invoke")
        if self._on_invoke:
            self._on_invoke()
        elif self._on_click:
            self._on_click()

    def click_input(self):
        self.methods.append("click_input")
        if self._on_click:
            self._on_click()

    def double_click_input(self):
        self.methods.append("double_click_input")
        if self._on_click:
            self._on_click()

    def select(self):
        self.methods.append("select")
        if self._on_invoke:
            self._on_invoke()


class FakeWindow:
    def __init__(self):
        self.elements = []
        self.keys = []
        self.on_enter = None

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "MelodyBox"

    def set_focus(self):
        pass

    def descendants(self):
        return list(self.elements)

    def rectangle(self):
        return Rect(0, 0, 1400, 900)

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys == "{ENTER}" and self.on_enter:
            self.on_enter()


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    """One session; media() can be made to refuse."""

    def __init__(self, media, on_next=None, refuse=()):
        self.media_state = media
        self.on_next = on_next
        self.refuse = set(refuse)
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append((action, prefer_app))
        if action in self.refuse:
            raise SurfaceUnavailable(
                f"session refused {action}, still "
                f"{'playing' if self.media_state.playing else 'paused'}")
        if action == "next" and self.on_next:
            self.on_next()
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


def spotify_windows():
    return [WindowInfoLite(
        42, "Paper Lanterns - June Cartographers", 2,
        "spotify.exe", foreground=True, rect=(0, 0, 1500, 950))]


def make_surface(audio, window=None, windows=None):
    now = [0.0]
    window = window or FakeWindow()

    def sleeper(seconds):
        now[0] += seconds
        advance = getattr(audio, "advance", None)
        if advance:
            advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: list(windows or spotify_windows()),
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)
    return surface, window, now


def paused_track(pos=231.0, dur=248.0):
    return MediaState(
        "Paper Lanterns", "June Cartographers", False,
        "Spotify.exe", position_s=pos, duration_s=dur,
        album="Atlas of Small Hours")


# ------------------------------------------------------------- resume
def test_resume_gsmtc_refused_app_play_button_same_position():
    audio = FakeAudio(paused_track(), refuse=("play",))
    window = FakeWindow()
    row_restarted = []

    def resume():
        audio.media_state.playing = True

    window.elements = [
        # Row button would restart the track: never this one.
        FakeElement(
            "Play Paper Lanterns by June Cartographers",
            "Button",
            on_invoke=lambda: row_restarted.append(True),
            rect=Rect(200, 200, 60, 60)),
        FakeElement("Play", "Button", on_invoke=resume,
                    rect=Rect(680, 850, 56, 56)),
        FakeElement("Next", "Button", rect=Rect(760, 850)),
    ]
    surface, _w, _n = make_surface(audio, window)
    out = surface.media_control("play")
    assert "Paper Lanterns" in out
    assert "app transport button" in out
    assert row_restarted == []
    assert audio.media_state.playing
    # Resumed, not restarted: position kept advancing from
    # the paused point instead of resetting near zero.
    assert audio.media_state.position_s > 200


def test_resume_all_routes_fail_honest_error_no_unverified():
    audio = FakeAudio(paused_track(), refuse=("play",))
    window = FakeWindow()
    window.elements = [
        FakeElement("Next", "Button", rect=Rect(760, 850))]
    surface, _w, _n = make_surface(audio, window)
    # Media key toggle also does nothing on this desktop.
    surface.press_key = lambda key: "key sent"
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("play")
    text = str(excinfo.value)
    assert "could not be verified" in text
    assert "still Paper Lanterns" in text
    assert "paused" in text
    assert "attempts:" in text
    assert "vision-counters[" in text
    assert not audio.media_state.playing


def test_resume_wrong_session_playing_never_claimed():
    # Generic session resumes a different track mid-song:
    # that is not the paused track resuming.
    audio = FakeAudio(paused_track(pos=40.0, dur=248.0))

    def wrong_play(action, prefer_app=""):
        audio.actions.append((action, prefer_app))
        audio.media_state = MediaState(
            "Unrelated Video", "Some Channel", True,
            "Spotify.exe", position_s=3.0, duration_s=600.0)
        return "evidence: playback playing"

    audio.media = wrong_play
    surface, _w, _n = make_surface(audio)
    surface.press_key = lambda key: "key sent"
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("play")
    assert "could not be verified" in str(excinfo.value)


class MultiSessionAudio:
    """Generic read-back names another app's paused session;
    the remembered paused track lives on its own source."""

    def __init__(self):
        self.target = paused_track()
        self.other = MediaState(
            "Cooking Show Ep 9", "Kitchen Channel", False,
            "Chrome", position_s=120.0, duration_s=1800.0)
        self.actions = []

    def now_playing(self, prefer_app=""):
        if prefer_app and prefer_app in "spotify.exe":
            return self.target
        return self.other

    def media(self, action, prefer_app=""):
        self.actions.append((action, prefer_app))
        if action == "play" and prefer_app in "spotify.exe":
            self.target.playing = True
            return "evidence: playback playing"
        if action == "play":
            self.other.playing = True
            return "evidence: playback playing"
        return "evidence: playback"

    def advance(self, seconds):
        if self.target.playing:
            self.target.position_s += seconds


def test_resume_remembered_paused_track_targeted_by_source():
    audio = MultiSessionAudio()
    surface, _w, _n = make_surface(audio)
    # Remember the exact paused track, then generic
    # read-back starts naming the other session.
    surface._last_media_state = paused_track()
    surface._last_media_at = surface._clock()
    out = surface.media_control("play")
    assert "Paper Lanterns" in out
    assert audio.target.playing
    assert not audio.other.playing
    assert ("play", "spotify.exe") in audio.actions


def test_pause_already_paused_verified_not_toggled():
    audio = FakeAudio(paused_track())
    surface, _w, _n = make_surface(audio)
    out = surface.media_control("pause")
    assert "already in requested state" in out
    assert audio.actions == []
    assert not audio.media_state.playing


# --------------------------------------------------- backend sessions
class Awaitable:
    def __init__(self, value):
        self._value = value

    def __await__(self):
        yield from ()
        return self._value


class FakeProps:
    def __init__(self, session):
        self.title = session.title
        self.artist = session.artist
        self.album_title = session.album


class FakeInfo2:
    def __init__(self, playing):
        self.playback_status = 4 if playing else 5


class FakeSession:
    def __init__(self, title, artist, playing, source,
                 album="", pos=0.0, refuse_play=False):
        self.title, self.artist = title, artist
        self.playing = playing
        self.source_app_user_model_id = source
        self.album = album
        self.pos = pos
        self.refuse_play = refuse_play
        self.actions = []
        self.props_calls = 0

    def try_get_media_properties_async(self):
        self.props_calls += 1
        return Awaitable(FakeProps(self))

    def get_playback_info(self):
        return FakeInfo2(self.playing)

    def get_timeline_properties(self):
        class TL:
            pass
        tl = TL()
        import datetime
        tl.position = datetime.timedelta(seconds=self.pos)
        tl.start_time = datetime.timedelta(0)
        tl.end_time = datetime.timedelta(seconds=248)
        return tl

    def try_play_async(self):
        self.actions.append("play")
        if self.refuse_play:
            return Awaitable(False)
        self.playing = True
        return Awaitable(True)

    def try_pause_async(self):
        self.actions.append("pause")
        self.playing = False
        return Awaitable(True)

    def try_toggle_play_pause_async(self):
        self.actions.append("toggle")
        self.playing = not self.playing
        return Awaitable(True)

    def try_skip_next_async(self):
        self.actions.append("next")
        self.album = "Reissue Two"
        self.pos = 0.4
        return Awaitable(True)

    def try_skip_previous_async(self):
        self.actions.append("previous")
        return Awaitable(True)


class FakeManager:
    def __init__(self, sessions, current=None):
        self._sessions = sessions
        self._current = current

    def get_sessions(self):
        return list(self._sessions)

    def get_current_session(self):
        return self._current


def backend(sessions, current=None):
    return PycawAudioBackend(
        media_manager=FakeManager(sessions, current),
        sleeper=lambda s: None, media_polls=8,
        media_poll_s=0)


def test_backend_tryplay_refused_session_toggle_resumes():
    session = FakeSession(
        "Paper Lanterns", "June Cartographers", False,
        "Spotify.exe", pos=231.0, refuse_play=True)
    out = backend([session], session).media_control(
        "play", prefer_app="spotify.exe")
    assert session.playing
    assert session.actions == ["play", "toggle"]
    assert "session toggle" in out


def test_backend_playing_session_outranks_paused_current():
    paused_other = FakeSession(
        "Cooking Show", "Kitchen", False, "Chrome")
    playing = FakeSession(
        "Harbour Lights", "The Fenwick Band", True,
        "Spotify.exe")
    audio = backend([paused_other, playing], paused_other)
    media = audio.now_playing()
    assert media.title == "Harbour Lights"


def test_backend_prefer_picks_playing_duplicate():
    stale = FakeSession(
        "Old Queue", "Someone", False, "Spotify.exe")
    live = FakeSession(
        "Harbour Lights", "The Fenwick Band", True,
        "Spotify.exe")
    audio = backend([stale, live], stale)
    assert audio.now_playing(
        prefer_app="spotify").title == "Harbour Lights"


def test_backend_next_version_landing_polls_fast():
    session = FakeSession(
        "Paper Lanterns", "June Cartographers", True,
        "Spotify.exe", album="Atlas of Small Hours",
        pos=90.0)
    out = backend([session], session).media_control(
        "next", prefer_app="spotify.exe")
    assert "Paper Lanterns" in out
    # Album-change landing recognised at once instead of
    # polling the full skip budget per version press.
    assert session.props_calls <= 4


# ---------------------------------------------------------------- next
def version_audio():
    state = {"album": 0}

    def on_next():
        state["album"] += 1
        audio.media_state = MediaState(
            "Paper Lanterns", "June Cartographers", True,
            "Spotify.exe", position_s=0.4, duration_s=248.0,
            album=f"Reissue {state['album']}")

    audio = FakeAudio(MediaState(
        "Paper Lanterns", "June Cartographers", True,
        "Spotify.exe", position_s=90.0, duration_s=248.0,
        album="Atlas of Small Hours"), on_next=on_next)
    return audio


def test_next_search_artist_context_escapes_version_trap():
    audio = version_audio()
    window = FakeWindow()

    def play_different():
        audio.media_state = MediaState(
            "Winter Apiary", "June Cartographers", True,
            "Spotify.exe", position_s=0.4, duration_s=200.0,
            album="Atlas of Small Hours")

    search_rows = [
        FakeElement("Top result", "Text", rect=Rect(200, 80)),
        FakeElement(
            "Play Paper Lanterns by June Cartographers",
            "Button", rect=Rect(200, 140)),
        FakeElement(
            "Play Winter Apiary by June Cartographers",
            "Button", on_invoke=play_different,
            rect=Rect(200, 200)),
    ]
    queue_rows = [
        FakeElement("Next up", "Text", rect=Rect(900, 100)),
        FakeElement(
            "Play Paper Lanterns by June Cartographers",
            "Button", rect=Rect(900, 160)),
        FakeElement(
            "Play Paper Lanterns by June Cartographers",
            "Button", rect=Rect(900, 220)),
        FakeElement("Search", "Edit", rect=Rect(300, 40)),
        FakeElement(
            "Atlas of Small Hours", "Button",
            on_invoke=lambda: setattr(window, "elements", [
                FakeElement(
                    "Play Paper Lanterns by "
                    "June Cartographers", "Button",
                    rect=Rect(200, 180)),
                FakeElement("Search", "Edit",
                            rect=Rect(300, 40)),
            ]),
            rect=Rect(900, 850)),
    ]
    window.elements = [
        FakeElement(
            "Queue", "Button",
            on_invoke=lambda: setattr(
                window, "elements", queue_rows),
            rect=Rect(1200, 850)),
    ]
    window.on_enter = lambda: setattr(
        window, "elements", search_rows)
    surface, _w, _n = make_surface(audio, window)
    out = surface.media_control("next")
    assert "Winter Apiary" in out
    assert "queue_jump=1" in out
    assert "search-artist" in out
    # Escaped by context, not by blind version skipping.
    assert [a for a, _p in audio.actions].count("next") == 3


def test_next_row_opens_page_then_play_followup():
    audio = version_audio()
    window = FakeWindow()

    def play_different():
        audio.media_state = MediaState(
            "Cedar Signal", "Moss & Pine", True,
            "Spotify.exe", position_s=0.4, duration_s=210.0,
            album="Field Notes")

    page_rows = [
        FakeElement("Cedar Signal", "Text",
                    rect=Rect(200, 100)),
        FakeElement("Play", "Button",
                    on_invoke=play_different,
                    rect=Rect(200, 180, 72, 72)),
        FakeElement("Pause", "Button", rect=Rect(680, 850)),
    ]
    queue_rows = [
        FakeElement("Next up", "Text", rect=Rect(900, 100)),
        FakeElement(
            "Play Cedar Signal by Moss & Pine", "Button",
            on_invoke=lambda: setattr(
                window, "elements", page_rows),
            rect=Rect(900, 160)),
    ]
    window.elements = [
        FakeElement(
            "Queue", "Button",
            on_invoke=lambda: setattr(
                window, "elements", queue_rows),
            rect=Rect(1200, 850)),
    ]
    surface, _w, _n = make_surface(audio, window)
    out = surface.media_control("next")
    assert "Cedar Signal" in out
    assert "opened then played" in out


def test_next_home_context_when_search_has_no_rows():
    audio = version_audio()
    window = FakeWindow()

    def play_different():
        audio.media_state = MediaState(
            "Glass Orchard", "The Fenwick Band", True,
            "Spotify.exe", position_s=0.4, duration_s=190.0,
            album="Greenhouse")

    home_rows = [
        FakeElement("Made for you", "Text",
                    rect=Rect(200, 80)),
        FakeElement(
            "Play Glass Orchard by The Fenwick Band",
            "Button", on_invoke=play_different,
            rect=Rect(200, 160)),
    ]
    queue_rows = [
        FakeElement("Next up", "Text", rect=Rect(900, 100)),
        FakeElement(
            "Play Paper Lanterns by June Cartographers",
            "Button", rect=Rect(900, 160)),
        FakeElement("Search", "Edit", rect=Rect(300, 40)),
        FakeElement(
            "Home", "Button",
            on_invoke=lambda: setattr(
                window, "elements", home_rows),
            rect=Rect(80, 120)),
    ]
    window.elements = [
        FakeElement(
            "Queue", "Button",
            on_invoke=lambda: setattr(
                window, "elements", queue_rows),
            rect=Rect(1200, 850)),
    ]
    # Search lands on a surface with no different rows and
    # no artist card; Home nav remains reachable there.
    window.on_enter = lambda: setattr(window, "elements", [
        FakeElement("No results", "Text", rect=Rect(200, 80)),
        FakeElement(
            "Home", "Button",
            on_invoke=lambda: setattr(
                window, "elements", home_rows),
            rect=Rect(80, 120)),
    ])
    surface, _w, _n = make_surface(audio, window)
    out = surface.media_control("next")
    assert "Glass Orchard" in out
    assert "home-context" in out


# ------------------------------------------------------------- pointer
def test_pointer_pre_move_between_commands_not_no_move():
    pos = [(774, 863)]
    guard = PointerCommandGuard(
        lambda: pos[-1], lambda p: pos.append(p))
    with guard:
        guard.note_pre_move((619, 690))
    assert guard.attribution == "external-pre-move"
    assert pos[-1] == (774, 863)  # never yanked to stale rest
    assert "pre_move=619,690->774,863" in guard.evidence
    assert "samples=" in guard.evidence


def test_pointer_no_pre_move_still_no_move():
    pos = [(300, 400)]
    guard = PointerCommandGuard(
        lambda: pos[-1], lambda p: pos.append(p))
    with guard:
        guard.note_pre_move((300, 400))
    assert guard.attribution == "no-move"


def _pointer_check(answer, start, end, moved=True):
    res = harness.CmdResult(
        "open apps", http=200, response={"answer": answer},
        real_pointer_moved=moved,
        pointer_start=start, pointer_end=end)
    checks = {c.name: c for c in harness.common_checks(
        res, expect_card=False)}
    return checks["real_pointer_not_moved_or_returned"]


def test_harness_guard_origin_mismatch_unverified_not_fail():
    check = _pointer_check(
        "pointer[origin=774,863 final=774,863 "
        "attribution=no-move landings=0]",
        [619, 690], [774, 863])
    assert check.ok is None
    assert "outside guard window" in check.evidence


def test_harness_move_after_guard_unverified_not_pass():
    check = _pointer_check(
        "pointer[origin=619,690 final=619,690 "
        "attribution=no-move landings=0]",
        [619, 690], [774, 863])
    assert check.ok is None
    assert "after guard window" in check.evidence


def test_harness_external_pre_move_unverified():
    check = _pointer_check(
        "pointer[origin=774,863 final=774,863 "
        "attribution=external-pre-move landings=0 "
        "pre_move=619,690->774,863]",
        [619, 690], [774, 863])
    assert check.ok is None


def test_harness_stranded_jarvis_landing_still_fails():
    check = _pointer_check(
        "pointer[origin=619,690 final=900,500 "
        "attribution=jarvis-returned landings=1]",
        [619, 690], [900, 500])
    assert check.ok is False


def test_surface_rest_tracking_labels_between_command_move():
    audio = FakeAudio(MediaState(
        "Paper Lanterns", "June Cartographers", True,
        "Spotify.exe", position_s=90.0, duration_s=248.0))
    surface, _w, _n = make_surface(audio)
    pos = [(300, 400)]
    surface._pointer_guard_factory = lambda **kw: \
        PointerCommandGuard(
            lambda: pos[-1], lambda p: pos.append(tuple(p)))
    out = surface.media_control("pause")
    assert "attribution=no-move" in out
    # Someone else moves the pointer while no command runs.
    pos.append((640, 720))
    out = surface.media_control("play")
    assert "attribution=external-pre-move" in out
    assert "pre_move=300,400->640,720" in out
    assert pos[-1] == (640, 720)  # not yanked back

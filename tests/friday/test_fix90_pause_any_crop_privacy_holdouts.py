"""Fix90 holdouts: pause-any-media + target-crop privacy.

PC smoke shape, generalised with unseen titles/apps/rects:
cleanup "Pause any music or video that is playing" errored
twice, and the T02 visual screenshot was withheld on privacy
although the declared target was foreground.  Pause must end
whatever is playing (advertisement, episode, video, untitled
or unknown-source session, several sessions, identity
changing mid-pause), already-paused must succeed without a
toggle, and failure must stay honest.  A target-window crop
must establish privacy by verified identity + overlap
redaction instead of withholding over sensitive neighbours
outside/below the crop, and must still withhold when a
sensitive body over the crop cannot be located or moves
over it mid-capture.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeDesktop, FakeElement, FakeWindow, Rect)

SCREEN = (0, 0, 1920, 1080)


def media(title, artist="", playing=True, source="Spotify.exe",
          pos=30.0, dur=210.0, album="First Pressing",
          kind="music"):
    return MediaState(title, artist, playing, source,
                      position_s=pos, duration_s=dur,
                      album=album, playback_type=kind)


class FakeAudio:
    """Several GSMTC sessions; generic read surfaces a playing
    one first, as the real backend does."""

    def __init__(self, sessions):
        self.sessions = list(sessions)
        self.actions = []
        self.prefer_apps = []
        self.refuse_sources = set()
        self.on_pause = None
        self.read_error = None
        self.pause_error = None

    def now_playing(self, prefer_app=""):
        self.prefer_apps.append(prefer_app)
        if self.read_error is not None:
            raise self.read_error
        if prefer_app:
            matches = [m for m in self.sessions
                       if prefer_app.lower()
                       in (m.source_app or "").lower()]
            if not matches:
                return MediaState()
            for m in matches:
                if m.playing:
                    return m
            return matches[0]
        for m in self.sessions:
            if m.playing:
                return m
        return self.sessions[0] if self.sessions \
            else MediaState()

    def media(self, action, prefer_app="", text=""):
        self.actions.append((action, prefer_app))
        if self.pause_error is not None and action == "pause":
            raise self.pause_error
        target = self.now_playing(prefer_app)
        if action == "pause":
            if (target.source_app or "").lower() \
                    in self.refuse_sources:
                raise SurfaceUnavailable(
                    "media session pause refused")
            if self.on_pause is not None:
                self.on_pause(target)
            else:
                target.playing = False
        elif action == "play":
            target.playing = True
        return "evidence: playback"


def make_surface(audio, windows=None, elements=None):
    now = [0.0]
    window = FakeWindow()
    window.elements = list(elements or [])
    wins = windows if windows is not None else [
        WindowInfoLite(42, "MelodyBox", 2, "spotify.exe",
                       foreground=True, rect=(0, 0, 1500, 950))]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: list(wins),
        audio=audio, sleeper=lambda s: now.__setitem__(
            0, now[0] + s),
        clock=lambda: now[0],
        window_focuser=lambda hwnd: True)
    surface.keys = []
    surface.press_key = lambda key: surface.keys.append(key)
    return surface, window


# ------------------------------------------------------------ pause
@pytest.mark.parametrize("state", [
    media("•", "", dur=18.0, album=""),                 # ad
    media("Harbour Talk Ep. 9", "The Hosts",
          source="PodcastApp.exe", dur=2400.0, album="",
          kind="unknown"),                              # episode
    media("Cooking Masterclass", "", source="chrome.exe",
          dur=3600.0, album="", kind="video"),          # video
    media("", "", source="", dur=None, album="",
          kind="unknown"),                              # unknown
    media("", "", source="vlc.exe", dur=5400.0, album="",
          kind="video"),                                # untitled
])
def test_pause_any_playing_shape(state):
    audio = FakeAudio([state])
    surface, _w = make_surface(audio)
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert state.playing is False
    assert surface.keys == []  # GSMTC sufficed, no toggle


@pytest.mark.parametrize("state", [
    media("•", "", playing=False, dur=18.0, album=""),
    media("Harbour Talk Ep. 9", "The Hosts", playing=False,
          source="PodcastApp.exe", album="", kind="unknown"),
    media("", "", playing=False, source="chrome.exe",
          album="", kind="video"),
    MediaState(),  # nothing playing at all
])
def test_pause_already_paused_is_success_without_toggle(state):
    audio = FakeAudio([state])
    surface, _w = make_surface(audio)
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert "already in requested state" in out
    assert audio.actions == []
    assert surface.keys == []


def test_pause_video_app_control_fallback():
    # GSMTC refuses; the browser's own exact Pause control
    # (not "Pause sync") is the fallback, verified by read-back.
    state = media("Cooking Masterclass", "",
                  source="chrome.exe", album="", kind="video")
    audio = FakeAudio([state])
    audio.refuse_sources = {"chrome.exe"}
    clicked = []
    elements = [
        FakeElement("Pause sync", "Button",
                    on_invoke=lambda: clicked.append("sync"),
                    rect=Rect(200, 120)),
        FakeElement(
            "Pause (k)", "Button",
            on_invoke=lambda: (clicked.append("pause"),
                               setattr(state, "playing", False)),
            rect=Rect(200, 820)),
    ]
    wins = [WindowInfoLite(7, "Cooking - Browser", 3,
                           "chrome.exe", foreground=True,
                           rect=(0, 0, 1600, 950))]
    surface, _w = make_surface(audio, wins, elements)
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert clicked == ["pause"]
    assert state.playing is False
    assert surface.keys == []


def test_pause_unknown_session_media_key_after_playing_proof():
    state = media("", "", source="", album="", kind="unknown")
    audio = FakeAudio([state])
    audio.refuse_sources = {""}
    surface, _w = make_surface(audio, windows=[])
    surface._click_transport_button = lambda action: False

    def toggle(key):
        surface.keys.append(key)
        state.playing = False
    surface.press_key = toggle
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert "untitled session" in out
    assert surface.keys == ["media_play_pause"]


def test_pause_identity_change_pauses_successor_too():
    ad = media("···", "", dur=15.0, album="")
    track = media("Harbour Lights", "June Cartographer")
    audio = FakeAudio([ad])

    def on_pause(target):
        target.playing = False
        audio.sessions = [track]  # ad ended onto the track
    audio.on_pause = on_pause
    surface, _w = make_surface(audio)
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert "Harbour Lights" in out
    assert track.playing is False


def test_pause_any_pauses_every_playing_session():
    song = media("Paper Lanterns", "The Alder Society")
    video = media("Cooking Masterclass", "",
                  source="chrome.exe", album="", kind="video")
    audio = FakeAudio([song, video])
    surface, _w = make_surface(audio)
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert song.playing is False and video.playing is False


def test_pause_remembered_track_does_not_hijack_video():
    video = media("", "", source="vlc.exe", album="",
                  kind="video")
    audio = FakeAudio([video])
    surface, _w = make_surface(audio)
    surface._last_media_state = media(
        "Earlier Tune", "Earlier Singer", playing=False)
    surface._last_media_at = 0.0
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert video.playing is False
    assert ("pause", "vlc.exe") in audio.actions
    assert ("pause", "spotify.exe") not in audio.actions


def test_pause_no_session_proven_is_success():
    audio = FakeAudio([])
    audio.read_error = RuntimeError("no session manager")
    err = SurfaceUnavailable("no media session found")
    err.media_fallback_safe = True
    err.media_no_session = True
    audio.pause_error = err
    surface, _w = make_surface(audio, windows=[])
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert "no media session" in out


def test_pause_still_playing_is_honest_error():
    state = media("Cooking Masterclass", "",
                  source="chrome.exe", album="", kind="video")
    audio = FakeAudio([state])
    audio.refuse_sources = {"chrome.exe"}
    wins = [WindowInfoLite(7, "Cooking - Browser", 3,
                           "chrome.exe", foreground=True,
                           rect=(0, 0, 1600, 950))]
    surface, _w = make_surface(audio, wins, elements=[
        FakeElement("Pause downloads", "Button",
                    rect=Rect(200, 820))])
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("pause")
    text = str(excinfo.value)
    assert "still playing" in text
    assert "Cooking Masterclass" in text
    assert "app pause control" in text
    assert "media key" in text
    assert state.playing is True
    assert surface.keys == ["media_play_pause"]  # bounded once


def test_pause_routing_shapes():
    from friday.human.desktop_routines import (
        match_desktop_command)
    for query in ("Pause any music or video that is playing",
                  "pause the episode", "stop the ad",
                  "pause any video that's playing",
                  "pause the podcast"):
        plan = match_desktop_command(query)
        assert plan is not None, query
        assert plan.steps[0].target == "pause", query
    assert match_desktop_command("pause the downloads") is None


# ---------------------------------------------------------- backend
class _Awaitable:
    def __init__(self, value):
        self._value = value

    def __await__(self):
        yield from ()
        return self._value


class _Session:
    def __init__(self, playing, title="", source="vlc.exe"):
        self.playing = playing
        self.title = title
        self.source_app_user_model_id = source
        self.actions = []

    def try_get_media_properties_async(self):
        session = self

        class Props:
            title = session.title
            artist = ""
            album_title = ""
            playback_type = "video"
        return _Awaitable(Props())

    def get_playback_info(self):
        class Info:
            playback_status = 4 if self.playing else 5
        return Info()

    def get_timeline_properties(self):
        return None

    def try_play_async(self):
        self.actions.append("play")
        self.playing = True
        return _Awaitable(True)

    def try_skip_next_async(self):
        return _Awaitable(True)

    def try_skip_previous_async(self):
        return _Awaitable(True)

    def try_pause_async(self):
        self.actions.append("pause")
        return _Awaitable(False)  # refuses, stays playing

    def try_toggle_play_pause_async(self):
        self.actions.append("toggle")
        self.playing = not self.playing
        return _Awaitable(True)


def _backend(session):
    from friday.windows.real_backends import PycawAudioBackend

    class Manager:
        def get_sessions(self):
            return [session]

        def get_current_session(self):
            return session
    return PycawAudioBackend(
        media_manager=Manager(), sleeper=lambda s: None,
        media_polls=3, media_poll_s=0)


def test_backend_untitled_session_toggle_pauses():
    session = _Session(playing=True)
    out = _backend(session).media_control("pause")
    assert "playback paused" in out
    assert session.playing is False
    assert session.actions == ["pause", "toggle"]


def test_backend_already_paused_sends_nothing():
    session = _Session(playing=False)
    out = _backend(session).media_control("pause")
    assert "already in requested state" in out
    assert session.actions == []


# ------------------------------------------------------- crop plan
def win(title, exe, rect, **kw):
    return {"title": title, "exe": exe, "rect": rect, **kw}


TARGET = win("Harbour Lights - June Cartographer",
             "spotify.exe", [200, 100, 1400, 900],
             foreground=True, hwnd=42)


def crop_plan(wins, **kw):
    return harness.target_crop_plan(
        wins, screen_rect=SCREEN, expect_exe="spotify.exe",
        target_hwnd=42, **kw)


def test_crop_neighbours_beside_and_below_do_not_withhold():
    wins = [
        TARGET,
        win("Chats", "whatsapp.exe", [1450, 100, 1900, 900],
            hwnd=51),
        win("diary.md - Notepad", "notepad.exe", [0, 0, 0, 0],
            hwnd=52),  # unredactable, but below the target
        {"title": "", "exe": "", "rect": None, "hwnd": 0,
         "enumeration_error": True},  # sentinel below target
    ]
    # The full-desktop plan still withholds over these.
    assert harness.redaction_plan(
        wins, screen_rect=SCREEN,
        expect_exe="spotify.exe")["withhold"] is True
    plan = crop_plan(wins)
    assert plan["withhold"] is False
    assert plan["rects"] == []
    assert plan["target_rect"] == (200, 100, 1400, 900)
    assert plan["target_visible_fraction"] == 1.0
    assert plan["target_foreground"] is True


def test_crop_sensitive_overlap_redacted_exactly():
    wins = [
        win("Inbox - Gmail", "chrome.exe",
            [1200, 700, 1800, 1000], hwnd=61),
        TARGET,
        win("diary.md - Notepad", "notepad.exe", [0, 0, 0, 0],
            hwnd=52),
    ]
    plan = crop_plan(wins)
    assert plan["withhold"] is False
    # Only the overlap with the crop is blacked out.
    assert plan["rects"] == [(1200, 700, 1400, 900)]
    assert 0.5 < plan["target_visible_fraction"] < 1.0


def test_crop_unreadable_overlap_redacted_beside_ignored():
    unreadable = win("", "chrome.exe", [200, 100, 500, 400],
                     hwnd=62, title_unknown=True)
    plan = crop_plan([unreadable, TARGET])
    assert plan["withhold"] is False
    assert plan["rects"] == [(200, 100, 500, 400)]
    beside = dict(unreadable, rect=[1500, 100, 1900, 400])
    plan = crop_plan([beside, TARGET])
    assert plan["withhold"] is False
    assert plan["rects"] == []


@pytest.mark.parametrize("above", [
    {"title": "", "exe": "", "rect": None, "hwnd": 0,
     "enumeration_error": True},
    "not-a-window",
    win("diary.md - Notepad", "notepad.exe", [0, 0, 0, 0],
        hwnd=63),
    win("", "chrome.exe", None, hwnd=64, title_unknown=True),
])
def test_crop_unlocatable_sensitive_above_withholds(above):
    plan = crop_plan([above, TARGET])
    assert plan["withhold"] is True
    assert plan["rects"] == []


def test_crop_identity_and_transparency_guards():
    spoof = win("Harbour Lights - June Cartographer",
                "telegram.exe", [200, 100, 1400, 900],
                foreground=True, hwnd=42)
    assert crop_plan([spoof])["withhold"] is True
    ghost = dict(TARGET, transparent=True)
    assert crop_plan([ghost])["withhold"] is True
    vault = win("Vault", "bitwarden.exe", [200, 100, 1400, 900],
                foreground=True, hwnd=42)
    assert harness.target_crop_plan(
        [vault], screen_rect=SCREEN,
        expect_exe="bitwarden.exe",
        target_hwnd=42)["withhold"] is True
    # No declared target at all: no crop shortcut.
    assert harness.target_crop_plan(
        [TARGET], screen_rect=SCREEN)["withhold"] is True


def test_crop_editor_band_still_redacted():
    editor = win("field-notes.txt - Notepad", "notepad.exe",
                 [200, 100, 1400, 900], foreground=True,
                 hwnd=42, tabs=["field-notes.txt", "diary.md"])
    plan = harness.target_crop_plan(
        [editor,
         win("Chats", "whatsapp.exe", [0, 0, 0, 0], hwnd=51)],
        expect_title="field-notes.txt", screen_rect=SCREEN,
        target_hwnd=42)
    assert plan["withhold"] is False
    (x0, y0, x1, y1), = plan["rects"]
    assert (x0, y0, x1) == (200, 100, 1400)
    assert y1 < 900  # document body stays visible


# ----------------------------------------------------- screenshot()
def test_screenshot_crop_reframes_and_redacts(tmp_path,
                                              monkeypatch):
    from PIL import Image
    img = Image.new("RGB", (1920, 1080), (200, 30, 30))
    for x in range(200, 1400):
        for y in (100, 500, 899):
            img.putpixel((x, y), (30, 200, 30))
    from PIL import ImageGrab
    monkeypatch.setattr(
        ImageGrab, "grab",
        lambda all_screens=True: img.copy())
    path = tmp_path / "crop.png"
    digest = harness.screenshot(
        path, redact_rects=((1200, 700, 1400, 900),),
        screen_rect=SCREEN, crop_rect=(200, 100, 1400, 900))
    assert digest and path.exists()
    saved = Image.open(path)
    assert saved.size == (1200, 800)  # neighbours not in frame
    assert saved.getpixel((1100, 700)) == (0, 0, 0)
    # Verify failure withholds the crop, no file left.
    assert harness.screenshot(
        path, screen_rect=SCREEN,
        crop_rect=(200, 100, 1400, 900),
        verify=lambda: False) is None
    assert not path.exists()
    # Unusable crop rect withholds.
    assert harness.screenshot(
        path, screen_rect=SCREEN,
        crop_rect=(0, 0, 0, 0)) is None
    assert not path.exists()


# -------------------------------------------------------- Harness
def _bare_harness(tmp_path):
    h = harness.Harness.__new__(harness.Harness)
    h.shots = tmp_path / "screenshots"
    h.shots.mkdir(parents=True)
    h.shots_taken = []
    h._exe_cache = {}
    h.logs = []
    h.log = lambda kind, **kw: h.logs.append((kind, kw))
    return h


def _crop_saving_screenshot(calls):
    from PIL import Image

    def fake(path, redact_rects=(), verify=None,
             screen_rect=None, crop_rect=None):
        calls.append({"rects": redact_rects,
                      "crop": crop_rect})
        if verify is not None and not verify():
            return None
        w = crop_rect[2] - crop_rect[0] if crop_rect else 1920
        hgt = crop_rect[3] - crop_rect[1] if crop_rect else 1080
        img = Image.new("RGB", (w, hgt), (40, 40, 90))
        for x in range(0, w, 40):
            for y in range(0, hgt, 40):
                if (x // 40 + y // 40) % 2:
                    for dx in range(40):
                        for dy in range(40):
                            if x + dx < w and y + dy < hgt:
                                img.putpixel(
                                    (x + dx, y + dy),
                                    (220, 220, 220))
        img.save(path)
        return "digest"
    return fake


def test_shot_reframes_to_crop_when_neighbours_withhold(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    wins = [
        TARGET,
        win("Chats", "whatsapp.exe", [1450, 100, 1900, 900],
            hwnd=51),
        win("diary.md - Notepad", "notepad.exe", [0, 0, 0, 0],
            hwnd=52),
        {"title": "", "exe": "", "rect": None, "hwnd": 0,
         "enumeration_error": True},
    ]
    monkeypatch.setattr(
        harness, "windows", lambda *a, **k: list(wins))
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)
    calls = []
    monkeypatch.setattr(
        harness, "screenshot", _crop_saving_screenshot(calls))
    out = h.shot("T02-playing", expect_exe="spotify.exe",
                 bring_target_forward=True, final_state=True)
    assert out is not None and out.exists()
    assert calls[0]["crop"] == (200, 100, 1400, 900)
    rec = h.shots_taken[-1]
    assert rec["crop_only"] is True
    assert rec["full_frame_withheld"] is True
    assert rec["target_content_visible"] is True
    assert harness.visual_evidence_check(
        h.shots_taken).ok is True
    blob = repr(h.logs) + repr(h.shots_taken)
    assert "diary" not in blob and "Chats" not in blob


def test_shot_crop_sensitive_moving_over_withholds_bounded(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    clean = [TARGET,
             win("diary.md - Notepad", "notepad.exe",
                 [0, 0, 0, 0], hwnd=52)]
    moved = [win("Inbox - Gmail", "chrome.exe",
                 [200, 100, 900, 700], hwnd=61), TARGET]
    state = {"n": 0}

    def fake_windows(*a, **k):
        state["n"] += 1
        # Plan sees the reframmable desktop; verification
        # always sees a sensitive window over the crop.
        return list(clean) if state["n"] % 2 == 1 \
            else list(moved)

    monkeypatch.setattr(harness, "windows", fake_windows)
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)
    calls = []
    monkeypatch.setattr(
        harness, "screenshot", _crop_saving_screenshot(calls))
    out = h.shot("T02-playing", expect_exe="spotify.exe",
                 bring_target_forward=True, final_state=True)
    assert out is None
    assert not (h.shots / "T02-playing.png").exists()
    assert 1 <= len(calls) <= 9  # bounded retakes
    rec = h.shots_taken[-1]
    assert rec["valid"] is False
    assert "withheld" in rec["reason"]
    assert harness.visual_evidence_check(
        h.shots_taken).ok is None

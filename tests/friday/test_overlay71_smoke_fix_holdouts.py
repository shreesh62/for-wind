"""Overlay71 holdouts: media-next escape exploration,
opened-but-error app rescue, pointer attribution.

Generalised from overlay70 PC smoke (1P/2F/1U): next exhausted
26 version skips with queue_jump=4 repeating the same escape;
file manager opened (what's-new foreground) yet SurfaceUnavailable;
pointer moved outside guard window / external pre-move read as
plain FAIL.  Songs, apps and coords here are unseen.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.pointer_layout import PointerCommandGuard
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import (
    LaunchSpec, WindowInfoLite, match_window, resolve_app)
from friday.windows.audio import MediaState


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
                 on_invoke=None):
        self.element_info = _Info(name, role, rect or Rect())
        self._on_invoke = on_invoke

    def invoke(self):
        if self._on_invoke:
            self._on_invoke()

    def click_input(self):
        if self._on_invoke:
            self._on_invoke()

    def double_click_input(self):
        if self._on_invoke:
            self._on_invoke()

    def select(self):
        if self._on_invoke:
            self._on_invoke()


class FakeWindow:
    def __init__(self):
        self.elements = []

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


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    def __init__(self, media, on_next=None):
        self.media_state = media
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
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


def make_surface(audio=None, window=None, windows=None,
                 launcher=None, resolver=None, **kw):
    now = [0.0]
    audio = audio or FakeAudio(MediaState(
        "Copper Meadow", "The Vale Singers", True,
        "Spotify.exe", position_s=30.0, duration_s=240.0,
        album="Field Notes"))

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(
            window or FakeWindow()),
        launcher=launcher or (
            lambda target, argument="",
            approved_target=None: "opened"),
        window_lister=lambda: list(windows or []),
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        app_resolver=resolver, **kw)
    return surface, audio, now


# ------------------------------------------------------- media rows
def test_numbered_band_row_parses_real_title_artist():
    surface, _a, _n = make_surface()
    before = MediaState(
        "Copper Meadow", "The Vale Singers", True,
        "Spotify.exe", position_s=30.0, duration_s=240.0)
    elements = [
        FakeElement("3", rect=Rect(100, 200, 30, 30)),
        FakeElement("Harbor Lights", rect=Rect(160, 200, 220, 30)),
        FakeElement("Mira Solace", rect=Rect(420, 200, 180, 30)),
        FakeElement("1,234,567", rect=Rect(640, 200, 120, 30)),
        FakeElement("Mar 4, 2025", rect=Rect(800, 200, 130, 30)),
        FakeElement("3:41", rect=Rect(970, 200, 60, 30)),
    ]
    rows = surface._queue_track_rows(elements, before)
    assert rows, "numbered row not parsed"
    _ctrl, title, artist, confidence, _double = rows[0]
    assert (title, artist) == ("Harbor Lights", "Mira Solace")
    assert confidence >= 2
    # Click target is the title element, not the index.
    assert _ctrl.element_info.name == "Harbor Lights"


def test_tried_rows_skipped_next_phase_explores_new():
    surface, audio, now = make_surface()
    before = audio.media_state
    clicked = []

    def row(title):
        el = FakeElement(
            f"Play {title} by Someone Else", role="Button",
            rect=Rect(100, 200, 400, 40),
            on_invoke=lambda t=title: clicked.append(t))
        return (el, title, "Someone Else", 3, False)

    rows = [row("Alpha Song"), row("Beta Song")]
    # Clicks never change identity: first call tries both,
    # second phase must not retry the same rows.
    surface._click_control = lambda ctrl, **kw: (
        ctrl.invoke(), True)[1]
    surface._verify_skip = lambda *a, **kw: (
        "unchanged", before)
    surface._play_button_followup = lambda *a, **kw: None
    deadline = now[0] + 100
    media, note = surface._activate_queue_rows(
        audio, before, rows, "next", deadline, "queue")
    assert media is None and clicked == [
        "Alpha Song", "Beta Song"]
    media, note = surface._activate_queue_rows(
        audio, before, rows, "next", deadline, "queue")
    assert media is None
    assert clicked == ["Alpha Song", "Beta Song"], note
    assert "tried=0" in note


def test_context_play_then_next_escapes_same_song_first():
    audio = FakeAudio(MediaState(
        "Copper Meadow", "The Vale Singers", True,
        "Spotify.exe", position_s=5.0, duration_s=240.0,
        album="Field Notes"))
    surface, audio, now = make_surface(audio=audio)
    before = MediaState(
        "Copper Meadow", "The Vale Singers", True,
        "Spotify.exe", position_s=90.0, duration_s=240.0,
        album="Field Notes")
    # Page Play lands same song (followup None), Next in the
    # new context lands a different track.
    def followup(*a, **kw):
        surface._last_play_followup_clicked = True
        return None
    surface._play_button_followup = followup
    landed = MediaState(
        "Winter Arcade", "June Cartographers", True,
        "Spotify.exe", position_s=2.0, duration_s=210.0,
        album="Northbound")

    def on_next():
        audio.media_state = landed
    audio.on_next = on_next
    surface._verify_skip = lambda *a, **kw: ("ok", landed)
    surface._vision_after_skip = lambda *a, **kw: True
    media, note = surface._context_play_then_next(
        audio, before, now[0] + 60, "context-artist")
    assert media is landed
    assert "play then next" in note


def test_search_anchor_rotates_and_splits_multi_artist():
    surface, audio, now = make_surface()
    before = MediaState(
        "Copper Meadow", "Various Artists, The Vale Singers",
        True, "Spotify.exe", position_s=30.0,
        duration_s=240.0)
    queries = []
    surface._spotify_navigate_search_box = (
        lambda q, deadline=None: queries.append(q))
    surface._context_rows_jump = lambda *a, **kw: (
        None, "no rows")
    surface._spotify_elements = lambda **kw: (None, [])
    surface._escape_state()["artists"] = ["Mira Solace"]
    for _ in range(3):
        surface._spotify_search_context_jump(
            audio, before, now[0] + 60)
    assert queries == [
        "Various Artists", "The Vale Singers", "Mira Solace"]
    media, note = surface._spotify_search_context_jump(
        audio, before, now[0] + 60)
    assert media is None and "no untried" in note


def test_queue_open_not_proven_by_now_playing():
    window = FakeWindow()
    window.elements = [
        FakeElement("Now Playing", role="Text",
                    rect=Rect(100, 800, 200, 30)),
        FakeElement("Queue", role="Button",
                    rect=Rect(400, 800, 80, 30)),
    ]
    surface, audio, now = make_surface(window=window)
    before = audio.media_state
    clicked = []
    surface._ensure_spotify_foreground = lambda **kw: None
    surface._spotify_elements = lambda **kw: (
        window, list(window.elements))
    surface._click_control = lambda ctrl, **kw: (
        clicked.append(ctrl.element_info.name), True)[1]
    surface._context_rows_jump = lambda *a, **kw: (
        None, "no rows")
    surface._spotify_search_context_jump = lambda *a: (
        None, "search none")
    surface._spotify_home_context_jump = lambda *a: (
        None, "home none")
    media, note = surface._spotify_queue_jump(
        audio, "next", before, now[0] + 60)
    assert media is None
    assert "Queue" in clicked, note


# ---------------------------------------------------------- app open
def _spec(**kw):
    base = dict(
        name="Filesmith", target=r"C:\Apps\filesmith.exe",
        kind="exe", process_names=("filesmith.exe",),
        title_hints=("filesmith",), source="test")
    base.update(kw)
    return LaunchSpec(**base)


def test_match_window_untitled_identity_and_fences():
    spec = _spec()
    untitled = WindowInfoLite(
        7, "", 300, "filesmith.exe",
        rect=(0, 0, 900, 700))
    assert match_window(spec, [untitled]) is untitled
    wrong = WindowInfoLite(
        8, "", 301, "other.exe", rect=(0, 0, 900, 700))
    assert match_window(spec, [wrong]) is None
    tiny = WindowInfoLite(
        9, "", 300, "filesmith.exe", rect=(0, 0, 80, 40))
    assert match_window(spec, [tiny]) is None
    titled = WindowInfoLite(
        10, "Home", 300, "filesmith.exe",
        rect=(0, 0, 900, 700))
    assert match_window(spec, [untitled, titled]) is titled


def test_resolve_app_unions_discovered_basename():
    spec = resolve_app(
        "rustyfiles",
        environ={"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"},
        exists=lambda p: str(p).replace("/", "\\").endswith(
            r"Programs\RustyFiles\rustyfiles.exe"),
        which=lambda name: None,
        registry_lookup=lambda name: None,
        start_menu_roots=[], scan=False)
    assert "rustyfiles.exe" in spec.process_names


def _open_surface(windows, launcher, timeout=0.3):
    def resolver(raw):
        return _spec()
    return DesktopSurface(
        desktop_factory=lambda: None, launcher=launcher,
        window_lister=lambda: list(windows),
        app_resolver=resolver, sleeper=lambda s: None,
        open_timeout_s=timeout, poll_s=0.01)


def test_open_untitled_main_plus_whats_new_dialog():
    windows = []

    def launcher(target, argument="", approved_target=None):
        windows.append(WindowInfoLite(
            7, "", 300, "filesmith.exe",
            rect=(0, 0, 900, 700)))
        windows.append(WindowInfoLite(
            8, "What's new", 300, "filesmith.exe",
            foreground=True, rect=(200, 150, 500, 400)))
        return "ok"

    evidence = _open_surface(windows, launcher).open(
        "filesmith")
    assert "Filesmith" in evidence and "is open" in evidence


def test_open_foreign_dialog_only_still_raises():
    windows = []

    def launcher(target, argument="", approved_target=None):
        windows.append(WindowInfoLite(
            8, "What's new", 999, "updater.exe",
            foreground=True, rect=(200, 150, 500, 400)))
        return "ok"

    with pytest.raises(SurfaceUnavailable) as exc:
        _open_surface(windows, launcher).open("filesmith")
    assert "observed delta" in str(exc.value)
    assert "updater.exe" in str(exc.value)


def test_open_deadline_rematch_window_appearing_late():
    windows = []
    calls = [0]

    def launcher(target, argument="", approved_target=None):
        return "ok"

    surface = _open_surface(windows, launcher, timeout=0.05)
    surface._windows  # must exist before replacing

    def late_windows():
        calls[0] += 1
        if calls[0] > 8 and not windows:
            windows.append(WindowInfoLite(
                7, "Home", 300, "filesmith.exe",
                foreground=True, rect=(0, 0, 900, 700)))
        return list(windows)
    surface._windows = late_windows
    evidence = surface.open("filesmith")
    assert "is open" in evidence


# ------------------------------------------------------------ pointer
def test_guard_restore_readback_mismatch_not_restored():
    pos = [(100, 100)]
    guard = PointerCommandGuard(
        lambda: pos[-1], lambda p: None)  # set silently no-ops
    with guard:
        guard.expect((500, 500))
        pos.append((500, 500))
    assert guard.attribution == "restore-failed"
    assert guard.restored is False
    assert guard.post == (500, 500)
    assert "post=500,500" in guard.evidence


def test_guard_pre_external_survives_attribution_overwrite():
    pos = [(640, 720)]
    guard = PointerCommandGuard(
        lambda: pos[-1],
        lambda p: pos.append(tuple(p)))
    with guard:
        guard.note_pre_move((300, 400))
        guard.expect((900, 500))
        pos.append((900, 500))
    assert guard.attribution == "jarvis-returned"
    assert "pre=external" in guard.evidence
    assert "pre_move=300,400->640,720" in guard.evidence
    assert guard.post == (640, 720)
    assert guard.restored is True


def _pointer_check(answer, start, end, moved=True):
    res = harness.CmdResult(
        "open apps", http=200, response={"answer": answer},
        real_pointer_moved=moved,
        pointer_start=start, pointer_submit=start,
        pointer_end=end)
    checks = {c.name: c for c in harness.common_checks(
        res, expect_card=False)}
    return checks["real_pointer_not_moved_or_returned"]


def test_harness_pre_external_restore_to_guard_origin_unverified():
    # T10 shape: external pre-move, guard origin elsewhere,
    # restore to guard origin, end there.  Not plain FAIL.
    check = _pointer_check(
        "pointer[origin=640,720 final=900,500 "
        "post=640,720 pre=external "
        "attribution=jarvis-returned landings=1 "
        "pre_move=300,400->640,720]",
        [300, 400], [640, 720])
    assert check.ok is None


def test_harness_pre_external_stranded_still_fails():
    check = _pointer_check(
        "pointer[origin=640,720 final=900,500 "
        "post=900,500 pre=external "
        "attribution=restore-failed landings=1 "
        "pre_move=300,400->640,720] "
        "pointer[origin=640,720 final=900,500 "
        "post=900,500 pre=none "
        "attribution=jarvis-returned landings=1]",
        [300, 400], [900, 500])
    assert check.ok is False


def test_harness_end_mismatch_missed_poll_not_pass():
    check = _pointer_check(
        "pointer[origin=300,400 final=300,400 "
        "post=300,400 pre=none attribution=no-move "
        "landings=0]",
        [300, 400], [640, 720], moved=False)
    assert check.ok is None  # after guard window, not pass

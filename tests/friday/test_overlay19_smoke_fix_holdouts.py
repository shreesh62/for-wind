"""Overlay19 smoke-fix holdouts (unseen titles/apps/modals).

Shapes generalised from the overlay18 PC smoke: exact track
playing under a still-open quick-search overlay, weird album
metadata, late GSMTC identity change after next, resume wrap
at track end, stale cannot-find modal that must actually
close, vision counters absent from evidence, OCR backend
reported unavailable despite being installed, duplicate app
windows accumulating.
"""
from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

from friday.human.surfaces import (
    DesktopSurface, OcrFallback, SurfaceUnavailable)
from friday.human.vision_loop import (
    Candidate, Expectation, VisionClosedLoop)
from friday.windows.app_launch import LaunchSpec, WindowInfoLite
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeDesktop, FakeElement, FakeWindow, Rect,
    make_surface, search_box)
from tests.friday.test_vision_closed_loop_holdouts import (
    FakeCapture, FakeVision, frame_bytes, verdict)


def hints():
    return [FakeElement("Navigate", "Text"),
            FakeElement("Enter Open", "Text"),
            FakeElement("Shift+Enter Play", "Text")]


def exact_audio(title="Copper Lane", artist="The Bells",
                position=40.0, duration=214.0, **kw):
    return FakeAudio(MediaState(
        title, artist, True, "Spotify.exe",
        position_s=position, duration_s=duration, **kw))


# ---------------------------------------------------- identity proof
@pytest.mark.parametrize("album", [
    "Toy Tiste", "Some Compilation Vol. 9", "", "Single",
    "Deluxe Edition (Remastered)", "A Show Name Weekly"])
@pytest.mark.parametrize("ptype", [
    "music", "Music", "MediaPlaybackType.Music", "audio",
    "unknown", "", 1])
def test_weird_album_and_type_spelling_never_reject_exact(
        album, ptype):
    media = MediaState(
        "Copper Lane", "The Bells", True, "opaque.aumid.xyz",
        position_s=10.0, duration_s=214.8, album=album,
        playback_type=ptype)
    assert DesktopSurface._track_identity_reason(
        media, "Copper Lane by The Bells",
        expected_duration_s=214.0) == ""


@pytest.mark.parametrize("media,query", [
    # combined-title episode shape, show in album field
    (MediaState("Copper Lane by The Bells", "", True,
                "Spotify.exe", duration_s=1800.0,
                album="Song Stories"),
     "Copper Lane by The Bells"),
    # cover: same title, different artist
    (MediaState("Copper Lane", "Studio Covers", True,
                "Spotify.exe", duration_s=214.0),
     "Copper Lane by The Bells"),
    # slowed version qualifier unrequested
    (MediaState("Copper Lane (Slowed Down)", "The Bells",
                True, "Spotify.exe", duration_s=280.0),
     "Copper Lane by The Bells"),
    # podcast genre session
    (MediaState("Copper Lane", "The Bells", True,
                "Spotify.exe", duration_s=214.0,
                genres=("Podcast",)),
     "Copper Lane by The Bells"),
    # video playback type
    (MediaState("Copper Lane", "The Bells", True,
                "Spotify.exe", duration_s=214.0,
                playback_type="video"),
     "Copper Lane by The Bells"),
    # duration contradicts candidate advertisement
    (MediaState("Copper Lane", "The Bells", True,
                "Spotify.exe", duration_s=900.0),
     "Copper Lane by The Bells"),
    # positively another player
    (MediaState("Copper Lane", "The Bells", True,
                "chrome.exe", duration_s=214.0),
     "Copper Lane by The Bells"),
])
def test_same_title_traps_still_rejected(media, query):
    assert DesktopSurface._track_identity_reason(
        media, query, expected_duration_s=214.0)


# ------------------------------------------------- overlay close
def _overlay_surface(on_key=None, elements=None):
    audio = exact_audio()
    window = FakeWindow()
    window.elements = elements if elements is not None \
        else [search_box()] + hints()
    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    surface._spotify_hwnd = 42
    surface._spotify_foreground_state = "foreground"
    return surface, window, audio


def test_overlay_close_escape_ignored_focus_escape_works():
    state = {"focused": False, "open": True}
    box = search_box()
    box.set_focus = lambda: state.__setitem__("focused", True)

    def on_key(keys):
        if keys == "{ESC}" and state["focused"]:
            state["open"] = False
    surface, window, _ = _overlay_surface(
        on_key, [box] + hints())
    orig = surface._spotify_elements

    def elements(deadline=None, cap=1200):
        win, els = orig(deadline=deadline, cap=cap)
        return win, els if state["open"] else [search_box()]
    surface._spotify_elements = elements
    assert surface._close_quick_search_overlay() is True
    assert surface._spotify_quick_search_open is False


def test_overlay_close_toggle_chord_works():
    state = {"open": True}

    def on_key(keys):
        if keys == "^K":
            state["open"] = False
    surface, window, _ = _overlay_surface(on_key)
    surface._spotify_elements  # must exist before replacing
    surface._spotify_elements = lambda deadline=None, cap=1200: (
        window, ([search_box()] + hints()) if state["open"]
        else [search_box()])
    assert surface._close_quick_search_overlay() is True
    assert "^K" in window.keys


def test_overlay_close_click_outside_works():
    state = {"open": True}
    clicks = []
    surface, window, _ = _overlay_surface()
    surface._pointer_clicker = lambda x, y: (
        clicks.append((x, y)), state.__setitem__("open", False))
    surface._spotify_elements = lambda deadline=None, cap=1200: (
        window, ([search_box()] + hints()) if state["open"]
        else [search_box()])
    # Escape/toggle do nothing in this fake (no on_key).
    assert surface._close_quick_search_overlay() is True
    assert clicks, "click-outside recovery never clicked"
    x, y = clicks[0]
    assert 0 <= x <= 1400 and 0 <= y <= 900


def test_overlay_close_truncated_unknown_never_claimed():
    surface, window, _ = _overlay_surface()

    def elements(deadline=None, cap=1200):
        surface._spotify_last_scan_truncated = True
        return window, []
    surface._spotify_elements = elements
    assert surface._close_quick_search_overlay() is False
    assert surface._spotify_quick_search_open is True


def test_overlay_close_background_sends_no_keys():
    surface, window, _ = _overlay_surface()
    surface._spotify_foreground_state = "background"
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: "background")
    assert surface._close_quick_search_overlay() is False
    assert window.keys == []


def test_exact_playing_overlay_stuck_done_with_note():
    surface, window, audio = _overlay_surface()
    # Overlay never closes; exact track keeps advancing.
    out = surface.media_control(
        "spotify_search_play", "Copper Lane by The Bells")
    assert "Copper Lane" in out
    assert "remained open" in out
    assert "overlay close not verified" in out
    assert "vision-counters[" in out
    assert "captures=" in out and "ocr_calls=" in out
    assert "vision_calls=" in out and "withheld=" in out
    assert "latency_ms=" in out


def test_exact_at_track_end_advancing_proof():
    audio = exact_audio(position=213.5, duration=214.0)
    window = FakeWindow()
    window.elements = [search_box()]
    surface, _ = make_surface(audio, window)
    media = surface._confirm_advancing(
        audio, "Copper Lane by The Bells", audio.media_state)
    assert media is not None


# --------------------------------------------------- next / resume
class LateAudio(FakeAudio):
    """Identity change lands only after several seconds."""

    def __init__(self, change_after_s, now):
        super().__init__(MediaState(
            "First Song", "First Artist", True, "Spotify.exe",
            position_s=100.0, duration_s=200.0))
        self.change_after_s = change_after_s
        self.now = now
        self.next_presses = 0

    def now_playing(self, prefer_app=""):
        if self.next_presses and \
                self.now[0] >= self.change_after_s:
            if self.media_state.title == "First Song":
                self.media_state = MediaState(
                    "Second Song", "Second Artist", True,
                    "Spotify.exe", position_s=1.0,
                    duration_s=180.0)
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "next":
            self.next_presses += 1
        elif action == "play":
            self.media_state.playing = True
        return "evidence: playback"


@pytest.mark.parametrize("lag", [2.0, 4.5, 7.0])
def test_next_late_identity_change_no_double_skip(lag):
    now = [0.0]
    audio = LateAudio(lag, now)
    window = FakeWindow()
    surface, _ = make_surface(audio, window)
    # make_surface sleeper advances its own clock; rewire to
    # the shared one the fake audio reads.
    surface._clock = lambda: now[0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)
    surface._sleep = sleeper
    out = surface.media_control("next")
    assert "Second Song" in out
    assert audio.next_presses == 1, audio.actions
    assert "vision-counters[" in out


def test_next_short_item_counts_with_note():
    now = [0.0]
    audio = LateAudio(0.0, now)
    audio.media_state.duration_s = 200.0
    orig = audio.now_playing

    def now_playing(prefer_app=""):
        media = orig(prefer_app)
        if media.title == "Second Song":
            media.duration_s = 30.0
            # Genuine short item carries its album; a short
            # fragment without album metadata is an
            # advertisement shape and is skipped past.
            media.album = "First Pressing"
        return media
    audio.now_playing = now_playing
    window = FakeWindow()
    surface, _ = make_surface(audio, window)
    surface._clock = lambda: now[0]
    surface._sleep = lambda s: (now.__setitem__(
        0, now[0] + s), audio.advance(s))
    out = surface.media_control("next")
    assert "Second Song" in out
    assert "short item" in out


def test_next_same_song_version_keeps_skipping():
    before = MediaState("Copper Lane", "The Bells", True,
                        "Spotify.exe", album="First Pressing",
                        position_s=200.0, duration_s=214.0)
    version = MediaState("Copper Lane", "The Bells", True,
                         "Spotify.exe", album="Reissue",
                         position_s=1.0, duration_s=214.0)
    assert not DesktopSurface._skip_identity_changed(
        before, version)
    assert DesktopSurface._same_song_version_transition(
        before, version)


@pytest.mark.parametrize("before_pos,after_pos,duration", [
    (254.0, 8.0, 266.0), (59.0, 1.0, 60.0),
    (179.0, 0.5, 180.0), (10.0, 12.0, 200.0)])
def test_resume_wrap_and_advance_success(
        before_pos, after_pos, duration):
    audio = FakeAudio(MediaState(
        "Copper Lane", "The Bells", False, "Spotify.exe",
        position_s=before_pos, duration_s=duration))

    def play(action, prefer_app=""):
        audio.actions.append(action)
        audio.media_state = MediaState(
            "Copper Lane", "The Bells", True, "Spotify.exe",
            position_s=after_pos, duration_s=duration)
        return "evidence: playback playing: Copper Lane"
    audio.media = play
    window = FakeWindow()
    surface, _ = make_surface(audio, window)
    out = surface.media_control("play")
    assert "resume verified" in out
    assert "vision-counters[" in out


def test_resume_queue_advances_after_end():
    audio = FakeAudio(MediaState(
        "Copper Lane", "The Bells", False, "Spotify.exe",
        position_s=213.0, duration_s=214.0))

    def play(action, prefer_app=""):
        audio.media_state = MediaState(
            "Next Tune", "Next Artist", True, "Spotify.exe",
            position_s=2.0, duration_s=190.0)
        return "evidence: playback playing: Next Tune"
    audio.media = play
    surface, _ = make_surface(audio, FakeWindow())
    out = surface.media_control("play")
    assert "resume verified" in out
    assert "Next Tune" in out


# -------------------------------------------------------- dialog
def _dialog_surface(pointer=None):
    window = FakeWindow()
    audio = FakeAudio()
    surface, _ = make_surface(audio, window)
    if pointer is not None:
        surface._pointer_clicker = pointer
    return surface, window


def _run_dialog(surface, button, button_name="ok",
                buttons=None, gone_after=None):
    """gone_after: set of method names after which the dialog
    is gone; _dialog_still_present reads surface._dlg_gone."""
    surface._dlg_gone = False
    cand = {"buttons": buttons or {button_name: button},
            "top_win": None, "win": None}
    decision = SimpleNamespace(button=button_name)
    snapshot = SimpleNamespace(body="cannot find old.txt")
    surface._dialog_still_present = (
        lambda *a, **k: not surface._dlg_gone)
    return surface._activate_dialog_button(
        cand, decision, snapshot, "", "dismiss_stale")


@pytest.mark.parametrize("closer", [
    "invoke", "click_input", "coordinate_click", "escape",
    "enter"])
def test_dialog_dismissal_methods_actually_close(closer):
    clicks = []
    surface, window = _dialog_surface(
        pointer=lambda x, y: clicks.append((x, y)))

    def mark():
        surface._dlg_gone = True
    button = FakeElement("OK", "Button", rect=Rect(
        600, 400, 90, 32))
    if closer == "invoke":
        button.invoke = mark
        button.click_input = lambda: None
    elif closer == "click_input":
        button.invoke = lambda: None
        button.click_input = mark
    elif closer == "coordinate_click":
        button.invoke = lambda: None
        button.click_input = lambda: None
        surface._pointer_clicker = lambda x, y: (
            clicks.append((x, y)), mark())
    else:
        button.invoke = lambda: None
        button.click_input = lambda: None
        key = "{ESC}" if closer == "escape" else "{ENTER}"
        window.on_key = lambda keys: mark() \
            if keys == key else None
    button.select = lambda: None
    gone, tried = _run_dialog(surface, button)
    assert gone, (closer, tried)
    assert closer in tried


def test_dialog_enter_never_used_with_create_alternative():
    surface, window = _dialog_surface()
    no_btn = FakeElement("No", "Button")
    yes_btn = FakeElement("Yes", "Button")
    no_btn.invoke = lambda: setattr(surface, "_dlg_gone", True)
    gone, tried = _run_dialog(
        surface, no_btn, button_name="no",
        buttons={"no": no_btn, "yes": yes_btn})
    assert gone and "enter" not in tried
    assert "{ENTER}" not in window.keys


def test_dialog_unclosable_honest_failure():
    surface, window = _dialog_surface(
        pointer=lambda x, y: None)
    button = FakeElement("OK", "Button")
    button.invoke = lambda: None
    button.click_input = lambda: None
    button.select = lambda: None
    gone, tried = _run_dialog(surface, button)
    assert not gone and tried


# ------------------------------------------------------------ OCR
def test_tesseract_found_in_standard_install_location():
    ocr = OcrFallback(
        environ={}, which=lambda name: None,
        exists=lambda path: "Program Files\\Tesseract" in path
        and "x86" not in path)
    assert ocr._find_tesseract().endswith(
        "Tesseract-OCR\\tesseract.exe")


def test_tesseract_env_override_and_path():
    ocr = OcrFallback(
        environ={"TESSERACT_CMD": r"D:\tools\tesseract.exe"},
        which=lambda name: None, exists=lambda p: False)
    assert ocr._find_tesseract() == r"D:\tools\tesseract.exe"
    ocr2 = OcrFallback(
        environ={}, which=lambda name: "/usr/bin/tesseract",
        exists=lambda p: False)
    assert ocr2._find_tesseract() == "/usr/bin/tesseract"


def _fake_pytesseract(monkeypatch, data):
    module = types.ModuleType("pytesseract")
    module.Output = SimpleNamespace(DICT="dict")
    module.pytesseract = SimpleNamespace(tesseract_cmd="")
    module.image_to_data = lambda image, output_type=None: data
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    return module


def test_ocr_warm_tesseract_status_and_line_grouping(
        monkeypatch, tmp_path):
    from PIL import Image
    img = tmp_path / "crop.png"
    Image.new("RGB", (400, 120), (255, 255, 255)).save(img)
    data = {
        "text": ["Cannot", "find", "old.txt", "OK"],
        "conf": [95, 94, 93, 96],
        "left": [10, 80, 130, 10], "top": [10, 10, 10, 60],
        "width": [60, 40, 70, 30], "height": [20] * 4,
        "block_num": [1, 1, 1, 1], "par_num": [1, 1, 1, 1],
        "line_num": [1, 1, 1, 2],
    }
    _fake_pytesseract(monkeypatch, data)
    ocr = OcrFallback(
        environ={}, which=lambda name: "/usr/bin/tesseract",
        exists=lambda p: False)
    status = ocr.backend_status()
    assert status["backend"] == "tesseract" and status["warm"]
    assert ocr.warm
    obs = ocr.read(str(img))
    labels = [e.label for e in obs.elements]
    assert "Cannot find old.txt" in labels
    assert "OK" in labels
    assert ocr.backend == "tesseract"


def test_ocr_rapidocr_failure_falls_back_to_tesseract(
        monkeypatch, tmp_path):
    from PIL import Image
    img = tmp_path / "crop.png"
    from PIL import ImageDraw
    frame = Image.new("RGB", (200, 80), (255, 255, 255))
    ImageDraw.Draw(frame).rectangle(
        [5, 5, 60, 30], fill=(0, 0, 0))
    frame.save(img)
    data = {"text": ["Hello"], "conf": [90], "left": [5],
            "top": [5], "width": [50], "height": [20],
            "block_num": [1], "par_num": [1], "line_num": [1]}
    _fake_pytesseract(monkeypatch, data)

    def broken_engine(path):
        raise RuntimeError("onnx session failed")
    ocr = OcrFallback(
        engine=broken_engine, environ={},
        which=lambda name: "/usr/bin/tesseract",
        exists=lambda p: False)
    obs = ocr.read(str(img))
    assert [e.label for e in obs.elements] == ["Hello"]
    assert ocr.backend == "tesseract"


def test_dialog_ocr_warm_backend_not_skipped():
    surface, _window = _dialog_surface()
    surface._ocr_fallback = SimpleNamespace(
        warm=True, _engine=None,
        read=lambda path: SimpleNamespace(elements=[]))
    surface._screenshot_fn = lambda: "crop.png"
    pairs, checked = surface._ocr_dialog_pair(
        lambda elements: None)
    assert pairs == [] and checked is False  # read ran, no text
    surface._ocr_fallback.read = lambda path: SimpleNamespace(
        elements=[SimpleNamespace(label="Cannot find x")])
    pairs, checked = surface._ocr_dialog_pair(
        lambda elements: None)
    assert checked is True


# ---------------------------------------------- vision counters
def test_vision_counters_in_error_evidence():
    audio = FakeAudio(MediaState(
        "Other", "Someone", False, "Spotify.exe",
        position_s=5.0, duration_s=100.0))
    window = FakeWindow()
    window.elements = [search_box()]
    surface, _ = make_surface(audio, window, budget=3.0)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control(
            "spotify_search_play", "Copper Lane by The Bells")
    assert "vision-counters[" in str(excinfo.value)
    assert "captures=" in str(excinfo.value)


def test_vision_withheld_counter():
    vision = FakeVision(verdict())
    vl = VisionClosedLoop(
        capture=FakeCapture(), ocr=None, vision=vision)
    before = vl.stats_snapshot()
    decision = vl.verify_before(
        Expectation(action="click", label="Password",
                    kind="button", consequential=True,
                    window_rect=(0, 0, 800, 600),
                    target_bounds=(100, 100, 200, 40)),
        [Candidate(label="Password", kind="button",
                   bounds=(100, 100, 200, 40)),
         Candidate(label="Password", kind="dialog",
                   bounds=(100, 200, 200, 40))],
        foreground=True, occluded=False)
    suffix = vl.evidence_suffix(before)
    assert "vision-counters[" in suffix
    assert "captures=1" in suffix
    assert "withheld=1" in suffix
    # Sensitive crop never reached the vision model.
    assert vision.calls == [] and decision.withheld


def test_reader_available_includes_ocr_only():
    vl = VisionClosedLoop(
        capture=FakeCapture(),
        ocr=lambda path, region: [("Copper Lane", (0, 0, 9, 9))],
        vision=None)
    assert vl.reader_available and vl.ocr_available
    assert not vl.vision_available


# ------------------------------------------- duplicate windows
def _open_surface(windows, spec, focuser=None):
    launches = []
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(FakeWindow()),
        launcher=lambda target, argument="",
        approved_target=None: launches.append(
            (target, argument)) or "opened",
        window_lister=lambda: list(windows),
        audio=FakeAudio(),
        app_resolver=lambda target: spec,
        sleeper=lambda s: None,
        window_focuser=focuser or (lambda hwnd: False))
    return surface, launches


@pytest.mark.parametrize("name,exe,title,process", [
    ("Calculator", "calc.exe", "Calculator",
     "calculatorapp.exe"),
    ("Paint", "mspaint.exe", "Untitled - Paint",
     "mspaint.exe"),
    ("Notepad", "notepad.exe", "notes.txt - Notepad",
     "notepad.exe"),
    ("Spotify", "Spotify.exe", "Copper Lane - Spotify",
     "spotify.exe"),
])
def test_open_reuses_existing_window_no_duplicate(
        name, exe, title, process):
    spec = LaunchSpec(name, exe, "exe", (process,),
                      (name.lower(),), "test")
    win = WindowInfoLite(7, title, 3, process,
                         foreground=False,
                         rect=(0, 0, 900, 700))
    surface, launches = _open_surface([win], spec)
    out = surface.open(name)
    assert launches == [], out
    assert "already open" in out
    assert "vision-counters[" in out


def test_open_unknown_app_title_reuse():
    spec = LaunchSpec("IDLE", "idle.lnk", "shortcut", (),
                      ("idle",), "test")
    win = WindowInfoLite(9, "IDLE Shell 3.12", 4,
                         "pythonw.exe", foreground=True,
                         rect=(0, 0, 900, 700))
    surface, launches = _open_surface([win], spec)
    out = surface.open("IDLE")
    assert launches == [] and "already open" in out


def test_open_generic_file_manager_reuses_existing():
    spec = LaunchSpec("File Explorer", "explorer.exe", "exe",
                      ("explorer.exe",),
                      ("file explorer", "home"), "test",
                      "shell:MyComputerFolder")
    win = WindowInfoLite(11, "Home - File Explorer", 5,
                         "explorer.exe", foreground=True,
                         rect=(0, 0, 1000, 700))
    surface, launches = _open_surface([win], spec)
    out = surface.open("File Explorer")
    assert launches == [], out
    assert "already open" in out


def test_open_specific_folder_still_launches(tmp_path):
    folder = tmp_path / "Projects"
    folder.mkdir()
    spec = LaunchSpec("Projects", str(folder), "folder",
                      ("explorer.exe",),
                      ("projects", "file explorer"), "test",
                      str(folder))
    win = WindowInfoLite(11, "Home - File Explorer", 5,
                         "explorer.exe", foreground=True,
                         rect=(0, 0, 1000, 700))
    windows = [win]
    surface, launches = _open_surface(windows, spec)
    orig_launch = surface._launcher

    def launch(target, argument="", approved_target=None):
        windows.append(WindowInfoLite(
            12, "Projects - File Explorer", 5,
            "explorer.exe", foreground=True,
            rect=(0, 0, 1000, 700)))
        return orig_launch(target, argument=argument,
                           approved_target=approved_target)
    surface._launcher = launch
    out = surface.open(str(folder))
    assert launches, out
    assert "Projects" in out


# ------------------------------------------- editor visual proof
def test_editor_visual_blank_then_visible_retake():
    frames = [frame_bytes(blank=True), frame_bytes(blank=True),
              frame_bytes(text="field notes")]
    capture = FakeCapture()
    calls = {"n": 0}

    def cap(region):
        capture.regions.append(tuple(region))
        data = frames[min(calls["n"], len(frames) - 1)]
        calls["n"] += 1
        return data
    vision = FakeVision(verdict(
        label="field-notes.txt", kind="other"))
    vl = VisionClosedLoop(capture=cap, ocr=None, vision=vision)
    surface, _ = _dialog_surface()
    surface._vision_loop = vl
    win = WindowInfoLite(
        21, "field-notes.txt - Notepad", 6, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))
    surface._window_lister = lambda: [win]
    surface._window_focuser = lambda hwnd: True
    note = surface._vision_verify_editor(
        "field-notes.txt", FakeWindow())
    assert "visually verified" in note, note
    assert calls["n"] >= 3


def test_editor_visual_ocr_reader_counts():
    vl = VisionClosedLoop(
        capture=FakeCapture(frame_bytes(text="field notes")),
        ocr=lambda path, region: [
            ("field-notes.txt editor visible not blank",
             (0, 0, 100, 20))],
        vision=None)
    surface, _ = _dialog_surface()
    surface._vision_loop = vl
    win = WindowInfoLite(
        21, "field-notes.txt - Notepad", 6, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))
    surface._window_lister = lambda: [win]
    surface._window_focuser = lambda hwnd: True
    note = surface._vision_verify_editor(
        "field-notes.txt", FakeWindow())
    assert "visually verified" in note, note


def test_reopen_attribution_evidence(tmp_path):
    target = tmp_path / "field-notes.txt"
    target.write_text("alpha line\n", encoding="utf-8", newline="")
    surface, _ = _dialog_surface()
    surface.dismiss_stale_file_dialogs = (
        lambda keep_path="", budget_s=6.0: ["Cannot find"])
    surface._find_file_tab = lambda filename, budget_s=2.0: (
        SimpleNamespace(element_info=SimpleNamespace(
            handle=33)), object())
    surface._close_tab_by_name = (
        lambda filename, keep_path="", budget_s=8.0,
        known=None: True)
    surface.open = lambda raw, _recover_dialogs=True: (
        "evidence: opened")
    surface._blocking_dialog_after = (
        lambda raw, budget_s=6.0: "")
    editor = FakeWindow()
    editor.elements = [FakeElement(
        "", "Document", value="alpha line\n")]
    surface._select_exact_file_tab = (
        lambda filename, budget_s=2.0: (
            editor, object(), True))
    surface._window_lister = lambda: [WindowInfoLite(
        33, "field-notes.txt - Notepad", 6, "notepad.exe",
        foreground=True, rect=(0, 0, 900, 700))]
    surface._window_focuser = lambda hwnd: True
    surface._vision_verify_editor = lambda filename, win: (
        "; editor visually verified visible")
    out = surface.close_and_reopen_file(str(target))
    assert "close verified" in out
    assert "reopen verified" in out
    assert "vision-counters[" in out


def test_write_exact_modal_handled_inconclusive_scan_done(
        tmp_path):
    target = tmp_path / "note.txt"
    surface, _ = _dialog_surface()
    surface.open = lambda raw, _recover_dialogs=True: (
        "evidence: opened")
    def blocking(raw, budget_s=6.0):
        surface._last_blocking_recovered = 1
        return ("could not verify no stale dialog is showing "
                "(inconclusive: scanned 0 of 1)")
    surface._blocking_dialog_after = blocking
    out = surface.write_file(str(target), "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"
    assert "dismissed and verified gone" in out
    assert "vision-counters[" in out


def test_write_exact_modal_unclosable_honest_error(tmp_path):
    target = tmp_path / "note.txt"
    surface, _ = _dialog_surface()
    surface.open = lambda raw, _recover_dialogs=True: (
        "evidence: opened")
    surface._blocking_dialog_after = lambda raw, budget_s=6.0: (
        "Cannot find old.txt (dialog did not dismiss via "
        "invoke, click_input on 'ok')")
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.write_file(str(target), "hello\n")
    assert "still showing" in str(excinfo.value)
    assert "vision-counters[" in str(excinfo.value)

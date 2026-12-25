"""Overlay20 smoke-fix holdouts (unseen titles/apps/modals).

Shapes generalised from the overlay19 PC smoke: exact track
already loaded paused then playing+advancing under a still-open
quick-search overlay (errored), next queue full of same
title+artist versions (bound exhausted), plain cannot-find OK
modal flat in the editor host beside sensitive neighbour tabs
(never invoked), vision counters=0 / appended past truncation.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.human.vision_loop import VisionClosedLoop
from friday.windows.app_launch import WindowInfoLite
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


# ------------------------------------------------------------- editor
class HostWindow:
    """Tabbed editor host: flat modal text + OK beside tabs."""

    def __init__(self, title="field-notes.txt - Notepad",
                 handle=77):
        self._title = title
        self.element_info = SimpleNamespace(
            name=title, control_type="Window", handle=handle,
            rectangle=Rect(100, 100, 900, 700))
        self.elements = []
        self.keys = []
        self.on_key = None
        self.focused = 0

    def window_text(self):
        return self._title

    def children(self):
        return list(self.elements)

    def descendants(self):
        return list(self.elements)

    def exists(self, timeout=0):
        return True

    def set_focus(self):
        self.focused += 1

    def rectangle(self):
        return Rect(100, 100, 900, 700)

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if self.on_key:
            self.on_key(keys)


def editor_surface(host, tmp_path, *, vision_loop=None,
                   pointer=None, focuser=None, launcher=None):
    now = [0.0]
    infos = [WindowInfoLite(
        77, host.window_text(), 7, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(host),
        launcher=launcher or (
            lambda target, argument="",
            approved_target=None: "opened"),
        window_lister=lambda: list(infos),
        audio=FakeAudio(),
        sleeper=lambda s: now.__setitem__(0, now[0] + s),
        clock=lambda: now[0],
        pointer_clicker=pointer,
        window_focuser=focuser or (lambda hwnd: True))
    if vision_loop is not None:
        surface._vision_loop = vision_loop
    return surface, infos


def modal_elements(host, missing="old-note-9f2.txt",
                   invoke_works=True, click_works=True,
                   neighbour="private-diary.txt",
                   selected="field-notes.txt",
                   document_value=""):
    state = {"gone": False}

    def dismiss():
        state["gone"] = True
        host.elements = [
            e for e in host.elements
            if e.element_info.name not in (
                "OK",) and "Cannot find" not in
            e.element_info.name]

    ok = FakeElement("OK", "Button",
                     rect=Rect(500, 420, 90, 32))
    ok.invoke = dismiss if invoke_works else (lambda: None)
    ok.click_input = dismiss if click_works else (lambda: None)
    tab_n = FakeElement(neighbour, "TabItem",
                        rect=Rect(120, 110, 180, 28))
    tab_s = FakeElement(selected, "TabItem", selected=True,
                        rect=Rect(310, 110, 180, 28))
    text = FakeElement(
        f"Cannot find the C:\\Users\\someone\\Documents\\"
        f"{missing} file.", "Text",
        rect=Rect(300, 300, 420, 40))
    doc = FakeElement("", "Document", value=document_value)
    host.elements = [tab_n, tab_s, doc, text, ok]
    return state, ok, tab_n


def ocr_loop():
    vision = FakeVision(verdict(label="OK", kind="dialog"))
    loop = VisionClosedLoop(
        capture=FakeCapture(frame_bytes(text="Cannot find")),
        ocr=lambda path, region: [
            ("Cannot find the old file", (0, 0, 200, 20)),
            ("OK", (200, 60, 40, 20))],
        vision=vision)
    return loop, vision


def test_modal_at_write_start_invoked_counters_early(
        tmp_path):
    host = HostWindow()
    state, ok, neighbour = modal_elements(host)
    loop, vision = ocr_loop()
    focused = []
    surface, _infos = editor_surface(
        host, tmp_path, vision_loop=loop,
        focuser=lambda hwnd: focused.append(hwnd) or True)
    target = tmp_path / "field-notes.txt"
    out = surface.write_file(str(target), "alpha\n")
    assert state["gone"]
    assert neighbour.methods == []
    # Counters + modal diagnostic near the front, not appended
    # past where a harness truncates the answer.
    assert out.index("vision-counters[") < 30
    assert "captures=1" in out or "captures=2" in out
    assert "ocr_calls=1" in out or "ocr_calls=2" in out
    assert "modal-recovery[phase=write-start found=1" in out
    assert "method=invoke" in out and "gone=1" in out
    # Private editor crop never reached the vision model.
    assert vision.calls == []


def test_modal_at_reopen_start_and_after_open(tmp_path):
    target = tmp_path / "field-notes.txt"
    target.write_text("alpha\n", encoding="utf-8", newline="")
    host = HostWindow()
    state, _ok, neighbour = modal_elements(
        host, document_value="alpha\n")
    surface, _ = editor_surface(host, tmp_path)
    surface._find_file_tab = lambda filename, budget_s=2.0: (
        host, object())
    surface._close_tab_by_name = (
        lambda filename, keep_path="", budget_s=8.0,
        known=None: True)
    surface.open = lambda raw, _recover_dialogs=True: (
        "evidence: opened")
    surface._select_exact_file_tab = (
        lambda filename, budget_s=2.0: (host, object(), True))
    surface._vision_verify_editor = lambda filename, win: (
        "; editor visually verified visible")
    out = surface.close_and_reopen_file(str(target))
    assert state["gone"] and neighbour.methods == []
    assert "modal-recovery[" in out
    assert out.index("vision-counters[") < 30
    assert "close verified" in out and "reopen verified" in out


def test_stacked_modals_both_dismissed(tmp_path):
    host = HostWindow()
    surface, _ = editor_surface(host, tmp_path)
    first, _ok, _n = modal_elements(host, missing="one-old.txt")
    orig_invoke = host.elements[-1].invoke

    def first_dismiss():
        orig_invoke()
        modal_elements(host, missing="two-old.txt")
    host.elements[-1].invoke = first_dismiss
    result = surface._editor_modal_recovery(
        keep_path=str(tmp_path / "field-notes.txt"),
        phase="write-start", budget_s=6.0)
    assert result["found"] == 2 and result["gone"]
    assert "found=2" in result["diag"]


def test_modal_invoke_and_click_fail_coordinate_works(tmp_path):
    host = HostWindow()
    state, _ok, _n = modal_elements(
        host, invoke_works=False, click_works=False)
    clicks = []

    def pointer(x, y):
        clicks.append((x, y))
        state["gone"] = True
        host.elements = [
            e for e in host.elements
            if "Cannot find" not in e.element_info.name
            and e.element_info.name != "OK"]
    surface, _ = editor_surface(host, tmp_path, pointer=pointer)
    result = surface._editor_modal_recovery(
        keep_path=str(tmp_path / "field-notes.txt"),
        phase="after-open", budget_s=6.0)
    assert result["gone"] and clicks
    assert "coordinate_click" in result["methods"]


def test_modal_focus_space_fallback(tmp_path):
    host = HostWindow()
    state, ok, _n = modal_elements(
        host, invoke_works=False, click_works=False)
    ok.set_focus = lambda: setattr(ok, "_focused", True)
    ok.has_focus = lambda: getattr(ok, "_focused", False)

    def on_key(keys):
        if " " in keys or "SPACE" in keys.upper():
            state["gone"] = True
            host.elements = [
                e for e in host.elements
                if "Cannot find" not in e.element_info.name
                and e.element_info.name != "OK"]
    host.on_key = on_key
    surface, _ = editor_surface(
        host, tmp_path, pointer=lambda x, y: None)
    result = surface._editor_modal_recovery(
        keep_path=str(tmp_path / "field-notes.txt"),
        phase="after-open", budget_s=6.0)
    assert result["gone"], result
    assert "focus_space" in result["methods"]


def test_modal_sensitive_neighbour_never_foregrounded(tmp_path):
    # Selected tab is the neighbour; invoke works pointer-free,
    # so the host must not be foregrounded/captured as a whole
    # and the neighbour tab never selected.
    host = HostWindow(title="private-diary.txt - Notepad")
    state, _ok, neighbour = modal_elements(
        host, selected="private-diary.txt",
        neighbour="field-notes.txt")
    focused = []
    loop, vision = ocr_loop()
    surface, infos = editor_surface(
        host, tmp_path, vision_loop=loop,
        focuser=lambda hwnd: focused.append(hwnd) or True)
    infos[0] = WindowInfoLite(
        77, host.window_text(), 7, "notepad.exe",
        foreground=False, rect=(100, 100, 900, 700))
    result = surface._editor_modal_recovery(
        keep_path=str(tmp_path / "field-notes.txt"),
        phase="write-start", budget_s=6.0)
    assert result["gone"] and state["gone"]
    assert neighbour.methods == []
    assert vision.calls == []  # local OCR only


def test_modal_about_missing_keep_file_not_swallowed(tmp_path):
    host = HostWindow()
    state, _ok, _n = modal_elements(
        host, missing="field-notes.txt")
    surface, _ = editor_surface(host, tmp_path)
    result = surface._editor_modal_recovery(
        keep_path=str(tmp_path / "field-notes.txt"),
        phase="write-start", budget_s=3.0)
    assert result["found"] == 0 and not state["gone"]


def test_save_dialog_never_answered_by_direct_path(tmp_path):
    host = HostWindow()
    host.elements = [
        FakeElement("Do you want to save changes?", "Text"),
        FakeElement("Save", "Button"),
        FakeElement("Don't Save", "Button")]
    for e in host.elements:
        e.invoke = lambda: pytest.fail("save dialog clicked")
    surface, _ = editor_surface(host, tmp_path)
    result = surface._editor_modal_recovery(
        keep_path=str(tmp_path / "field-notes.txt"),
        phase="write-start", budget_s=3.0)
    assert result["found"] == 0


# -------------------------------------------------------- exact play
def exact_audio(playing=False, position=70.0, **kw):
    return FakeAudio(MediaState(
        "Amber Road", "The Ferns", playing, "Spotify.exe",
        position_s=position, duration_s=266.0,
        album="Compilation Hits 2024",
        playback_type="music", **kw))


def test_exact_paused_resumed_existing_no_search():
    audio = exact_audio(playing=False)
    window = FakeWindow()
    window.elements = [search_box()]
    surface, _ = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Amber Road by The Ferns")
    assert "Amber Road" in out
    assert "resumed existing exact track" in out
    assert out.index("vision-counters[") < 30
    # No search navigation keys were sent.
    assert "^K" not in window.keys


def test_exact_playing_overlay_open_done_with_note_vision():
    audio = exact_audio(playing=True, position=115.0)
    window = FakeWindow()
    window.elements = [search_box()] + hints() + [
        FakeElement("Amber Road The Ferns Track", "ListItem",
                    selected=True)]
    surface, _ = make_surface(audio, window)
    loop = VisionClosedLoop(
        capture=FakeCapture(frame_bytes(text="Amber Road")),
        ocr=lambda path, region: [
            ("Amber Road", (0, 0, 120, 20)),
            ("The Ferns", (0, 30, 120, 20))],
        vision=None)
    surface._vision_loop = loop
    out = surface.media_control(
        "spotify_search_play", "Amber Road by The Ferns")
    assert "Amber Road" in out
    assert "remained open" in out
    assert "captures=1" in out or "captures=2" in out
    assert "ocr_calls=1" in out or "ocr_calls=2" in out
    assert out.index("vision-counters[") < 30


def test_exact_advancing_at_budget_expiry_not_error():
    # Overlay close scans eat the whole search budget; exact
    # advancing proof on grace deadline still wins.
    audio = exact_audio(playing=True, position=138.0)
    window = FakeWindow()
    window.elements = [search_box()] + hints()
    surface, now = make_surface(audio, window, budget=2.0)
    surface._spotify_quick_search_open = True
    media = surface._exact_advancing_rescue(
        audio, "Amber Road by The Ferns")
    assert media is not None and media.title == "Amber Road"
    assert "remained open" in surface._spotify_identity_note


def test_wrong_track_still_honest_error_counters_early():
    audio = FakeAudio(MediaState(
        "Other Tune", "Someone Else", True, "Spotify.exe",
        position_s=5.0, duration_s=100.0))
    window = FakeWindow()
    window.elements = [search_box()]
    surface, _ = make_surface(audio, window, budget=3.0)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control(
            "spotify_search_play", "Amber Road by The Ferns")
    assert str(excinfo.value).index("vision-counters[") == 0


# --------------------------------------------------------------- next
class QueueAudio(FakeAudio):
    """Queue of same title+artist versions, then a new track."""

    def __init__(self, versions, album_mode="rotate"):
        super().__init__(MediaState(
            "Amber Road", "The Ferns", True, "Spotify.exe",
            position_s=90.0, duration_s=266.0,
            album="First Compilation"))
        self.versions = versions
        self.album_mode = album_mode
        self.presses = 0

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "next":
            self.presses += 1
            if self.presses <= self.versions:
                album = (f"Compilation {self.presses}"
                         if self.album_mode == "rotate"
                         else "First Compilation")
                self.media_state = MediaState(
                    "Amber Road", "The Ferns", True,
                    "Spotify.exe", position_s=1.0,
                    duration_s=266.0, album=album)
            else:
                self.media_state = MediaState(
                    "Harbour Lights", "Mina Vale", True,
                    "Spotify.exe", position_s=1.0,
                    duration_s=190.0, album="Harbour")
        elif action == "play":
            self.media_state.playing = True
        return "evidence: playback"


@pytest.mark.parametrize("versions", [0, 1, 5, 12, 25])
def test_next_skips_same_song_versions(versions):
    audio = QueueAudio(versions)
    surface, _ = make_surface(audio, FakeWindow())
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert f"version_skips={versions}" in out
    assert out.index("skips=") < 130
    assert audio.presses == versions + 1


def test_next_same_album_position_reset_versions():
    audio = QueueAudio(3, album_mode="same")
    surface, _ = make_surface(audio, FakeWindow())
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert "version_skips=3" in out


def test_next_all_versions_honest_error_after_bound():
    audio = QueueAudio(40)
    surface, _ = make_surface(audio, FakeWindow())
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    text = str(excinfo.value)
    assert "version_skips=" in text[:160]
    assert "still Amber Road" in text
    assert audio.presses <= 28


def test_next_album_only_change_is_version_not_next():
    before = MediaState(
        "Amber Road", "The Ferns", True, "Spotify.exe",
        position_s=140.0, duration_s=266.0,
        album="Compilation Hits")
    after = MediaState(
        "Amber Road", "The Ferns", True, "Spotify.exe",
        position_s=41.0, duration_s=266.0,
        album="Summer Fiesta Mix")
    assert DesktopSurface._version_transition_vs(before, after)
    assert not DesktopSurface._skip_identity_changed(
        before, after)


# --------------------------------------------------------- vision T10
def test_editor_visual_local_ocr_redacts_tabs(tmp_path):
    host = HostWindow()
    _state, _ok, _n = modal_elements(host)
    host.elements = [
        e for e in host.elements
        if "Cannot find" not in e.element_info.name
        and e.element_info.name != "OK"]
    loop, vision = ocr_loop()
    surface, _ = editor_surface(
        host, tmp_path, vision_loop=loop)
    surface._select_exact_file_tab = (
        lambda filename, budget_s=2.0: (host, object(), True))
    note = surface._vision_verify_editor(
        "field-notes.txt", host)
    assert "visually verified" in note or \
        "visual proof" in note
    assert vision.calls == []

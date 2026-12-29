"""Fix97 holdouts: filename identity, OCR corruption, pointer flick.

Unseen-variation shapes from the round-2 literal human read:
a neighbour file whose name merely *contains* the target name
(old-notes.txt / notes.txt.bak for notes.txt) must never prove
tab selection, foregrounding, cursor anchoring or stale-dialog
ownership; an app-name substring in a tutorial title must not
focus Paint/CapCut; corrupt/low-confidence OCR rows must not
become clickable labels or crash the read; a fast two-sample
human pointer flick must not be yanked back as an OS warp.
"""
from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

from friday.human.pointer_layout import PointerCommandGuard
from friday.human.surfaces import DesktopSurface, OcrFallback


def _surface(windows=()):
    surface = DesktopSurface(
        window_lister=lambda: list(windows),
        sleeper=lambda s: None)
    return surface


def _info(hwnd, title, process="notepad.exe", foreground=False,
          rect=(0, 0, 800, 600)):
    return SimpleNamespace(
        hwnd=hwnd, title=title, process=process, pid=10 + hwnd,
        foreground=foreground, rect=rect)


# ------------------------------------------------ filename identity
@pytest.mark.parametrize("title", [
    "old-notes.txt - Notepad",
    "notes.txt.bak - Notepad",
    "xnotes.txt - Notepad",
    "my-notes.txt2 - Notepad",
])
def test_find_file_tab_title_substring_is_not_identity(title):
    surface = _surface([_info(7, title)])
    surface._uia_windows = lambda **kw: []
    win, tab = surface._find_file_tab("notes.txt", budget_s=0.5)
    assert win is None and tab is None


@pytest.mark.parametrize("title", [
    "notes.txt - Notepad",
    "notes.txt",
    "● notes.txt - Editor",
    "C:\\docs\\notes.txt - Editor",
])
def test_find_file_tab_exact_title_still_identity(title):
    info = _info(7, title)
    surface = _surface([info])
    surface._uia_windows = lambda **kw: []
    win, tab = surface._find_file_tab("notes.txt", budget_s=0.5)
    assert win is info and tab is None


def test_select_tab_neighbour_title_does_not_prove_selection():
    # Clicking the exact tab fails to select it; a *different*
    # window showing old-notes.txt is already up.  Its title
    # contains the target name as a substring, which must not
    # prove selection (that would foreground a neighbour doc).
    win = SimpleNamespace(window_text=lambda: "private.md - Editor")
    tab = SimpleNamespace(iface_selection_item=None)
    surface = _surface([_info(9, "old-notes.txt - Notepad",
                              foreground=True)])
    surface._find_file_tab = lambda name, budget_s=2.0: (win, tab)
    surface._click_control = lambda ctrl, **kw: None
    _win, _tab, selected = surface._select_exact_file_tab(
        "notes.txt", budget_s=0.3)
    assert selected is False


def test_reopen_end_state_foregrounds_exact_window_only():
    neighbour = _info(9, "old-notes.txt - Notepad")
    exact = _info(11, "notes.txt - Notepad")
    surface = _surface([neighbour, exact])
    surface._select_exact_file_tab = (
        lambda name, budget_s=2.0: (object(), None, True))
    surface._editor_content_exact = lambda win, raw: True
    surface._blocking_dialog_after = lambda raw, budget_s=3.0: ""
    brought = []
    surface._bring_hwnd_foreground = (
        lambda hwnd, attempts=3: brought.append(hwnd)
        or "foreground")
    verified, _note = surface._reopen_end_state(
        "notes.txt", "notes.txt")
    assert verified is True
    assert brought == [11]


def test_editor_anchor_never_points_at_neighbour_document():
    surface = _surface([
        _info(9, "old-notes.txt - Notepad", foreground=True,
              rect=(10, 10, 400, 300)),
        _info(12, "Notepad - private-diary.txt",
              rect=(500, 10, 400, 300)),
    ])
    assert surface.window_rect_for_title("notes.txt") is None
    assert surface.editor_window_rect("notes.txt") is None


def test_editor_anchor_exact_and_generic_still_work():
    surface = _surface([
        _info(9, "old-notes.txt - Notepad",
              rect=(10, 10, 400, 300)),
        _info(11, "notes.txt - Notepad", foreground=True,
              rect=(500, 10, 400, 300)),
    ])
    rect = surface.editor_window_rect("notes.txt")
    assert rect == (500.0, 10.0, 400.0, 300.0)
    generic = _surface([_info(3, "Untitled - Notepad",
                              rect=(20, 20, 400, 300))])
    assert generic.editor_window_rect("notes.txt") == (20.0, 20.0, 400.0, 300.0)


def test_stale_dialog_about_neighbour_file_is_dismissible(tmp_path):
    # Keep file notes.txt does not exist yet; the modal is about
    # old-notes.txt.  Substring ownership treated it as the keep
    # file's own missing error and left the clutter modal up.
    surface = _surface()
    cand = {
        "title": "Notepad",
        "texts": ["Cannot find old-notes.txt. "
                  "Do you want to create a new file?"],
        "buttons": {"yes": object(), "no": object()},
        "control_count": 5,
    }
    surface._dialog_candidates = lambda: [dict(cand)]
    out = surface._stale_dialog_candidates(
        str(tmp_path / "notes.txt"))
    assert len(out) == 1
    assert out[0]["dismiss_button"] == "no"


def test_stale_dialog_about_keep_file_itself_preserved(tmp_path):
    surface = _surface()
    cand = {
        "title": "Notepad",
        "texts": ["Cannot find notes.txt. "
                  "Do you want to create a new file?"],
        "buttons": {"yes": object(), "no": object()},
        "control_count": 5,
    }
    surface._dialog_candidates = lambda: [dict(cand)]
    out = surface._stale_dialog_candidates(
        str(tmp_path / "notes.txt"))
    assert out == []


# ------------------------------------------------ app focus identity
def _focus_surface(windows):
    surface = _surface(windows)
    focused = []
    surface._desktop = lambda: SimpleNamespace(
        window=lambda handle=None: SimpleNamespace(hwnd=handle))
    surface._materialise = lambda win: win
    surface._focus_window = lambda win: focused.append(win.hwnd)
    surface._set_window = lambda win, pinned=False: win
    return surface, focused


def test_paint_focus_skips_painting_tutorial_window():
    surface, focused = _focus_surface([
        _info(21, "Painting tutorial - Chrome",
              process="chrome.exe"),
        _info(22, "Untitled - Paint", process="mspaint.exe"),
    ])
    win = surface._focus_paint_window()
    assert win is not None and win.hwnd == 22
    assert focused == [22]


def test_capcut_focus_skips_capcut_tutorial_window():
    surface, focused = _focus_surface([
        _info(31, "CapCut tutorial - Chrome",
              process="chrome.exe"),
        _info(32, "project - CapCut", process="capcut.exe"),
    ])
    win, process, _title = surface._focus_capcut_window()
    assert win is not None and win.hwnd == 32
    assert process == "capcut.exe"
    assert focused == [32]


def test_paint_focus_title_only_exact_shape():
    surface, focused = _focus_surface([
        _info(21, "How to paint a fence", process=""),
        _info(22, "drawing.png - Paint", process=""),
    ])
    win = surface._focus_paint_window()
    assert win is not None and win.hwnd == 22
    assert focused == [22]


# ------------------------------------------------ OCR corruption
def test_rapidocr_corrupt_and_low_confidence_rows_skipped():
    rows = [
        None,
        "junk",
        [[None, "Ghost", 0.99]],
        [[[0, 0], [10]], "Broken", 0.99],
        [[[0, 0], [80, 0], [80, 20], [0, 20]], "Maybe", 0.05],
        [[[0, 0], [80, 0], [80, 20], [0, 20]], "NoScore"],
        [[[0, 30], [80, 30], [80, 50], [0, 50]], "Export", 0.92],
    ]
    # First row shape above is a list wrapping a row; flatten the
    # intended corrupt entries into one engine result.
    result = [rows[0], rows[1], rows[2][0], rows[3], rows[4],
              rows[5], rows[6]]
    ocr = OcrFallback(engine=lambda path: (result, None))
    obs = ocr.read("shot.png")
    assert [e.label for e in obs.elements] == ["Export"]


def _tesseract_obs(monkeypatch, tmp_path, data):
    from PIL import Image
    img = tmp_path / "crop.png"
    Image.new("RGB", (400, 120), (255, 255, 255)).save(img)
    module = types.ModuleType("pytesseract")
    module.Output = SimpleNamespace(DICT="dict")
    module.pytesseract = SimpleNamespace(tesseract_cmd="")
    module.image_to_data = lambda image, output_type=None: data
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    ocr = OcrFallback(
        environ={}, which=lambda name: "/usr/bin/tesseract",
        exists=lambda p: False)
    return ocr.read(str(img))


def test_tesseract_unknown_and_impossible_confidence_skipped(
        monkeypatch, tmp_path):
    data = {
        "text": ["Ghost", "Phantom", "Export"],
        "conf": [-1, 101, 95],
        "left": [10, 10, 10], "top": [10, 40, 70],
        "width": [60, 60, 60], "height": [20, 20, 20],
        "block_num": [1, 1, 1], "par_num": [1, 1, 1],
        "line_num": [1, 2, 3],
    }
    obs = _tesseract_obs(monkeypatch, tmp_path, data)
    assert [e.label for e in obs.elements] == ["Export"]


def test_tesseract_mismatched_arrays_do_not_crash(
        monkeypatch, tmp_path):
    data = {
        "text": ["Export", "Truncated", "Gone"],
        "conf": [95, 95],
        "left": [10, 10], "top": [10],
        "width": [60], "height": [20, 20, 20],
        "block_num": [1], "par_num": [1],
        "line_num": [1, 1],
    }
    obs = _tesseract_obs(monkeypatch, tmp_path, data)
    # Only the fully-described word may become a label.
    assert [e.label for e in obs.elements] == ["Export"]


# ------------------------------------------------ pointer flick
def test_fast_two_sample_human_flick_not_yanked_as_warp():
    state = {"point": (300, 400)}
    guard = PointerCommandGuard(
        lambda: state["point"],
        lambda p: state.update(point=tuple(p)))
    with guard:
        for point in [(900, 400), (1500, 400)]:
            state["point"] = point
            guard.observe(point)
    # A fast flick sampled twice is not a proven OS teleport:
    # leave the pointer where the hand put it, honestly labelled.
    assert state["point"] == (1500, 400)
    assert guard.attribution == "unknown"


def test_single_teleport_still_returned_as_warp():
    state = {"point": (300, 400)}
    guard = PointerCommandGuard(
        lambda: state["point"],
        lambda p: state.update(point=tuple(p)))
    with guard:
        state["point"] = (900, 850)
    assert state["point"] == (300, 400)
    assert guard.attribution == "os-warp-returned"

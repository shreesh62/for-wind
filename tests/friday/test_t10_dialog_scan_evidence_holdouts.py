"""Dialog-scan evidence holdouts: modal absence must be proven.

Smoke shape, generalised: T10 reopened the exact file and a
visual read showed no stale modal, yet ``no_stale_file_modal``
stayed UNVERIFIED because no dialog texts were captured --
"scanned, none found" and "never scanned" collapsed into the
same missing keys.  These holdouts vary editors, files, tab
sets, modal wordings and failure shapes: a conclusive scan
with no dialog text passes, every inconclusive shape stays
UNVERIFIED, a found modal fails without leaking its raw
text, and anchored OCR of the redacted shot is the only
fallback that can rescue an inconclusive UIA scan.
"""
from __future__ import annotations

import time

import pytest

import pc_text20_tasks as harness


class _Info:
    def __init__(self, name, role):
        self.name, self.control_type = name, role


class _Ctrl:
    def __init__(self, name="", role="Pane", children=(),
                 children_error=False, info_error=False):
        self._name, self._role = name, role
        self._children = list(children)
        self._children_error = children_error
        self._info_error = info_error

    @property
    def element_info(self):
        if self._info_error:
            raise RuntimeError("uia gone")
        return _Info(self._name, self._role)

    def children(self):
        if self._children_error:
            raise RuntimeError("uia gone")
        return list(self._children)

    def descendants(self):  # must never be used
        raise AssertionError("descendants() walk forbidden")


def _editor_root(tab="field-notes-7.txt", extra=()):
    return _Ctrl("editor", "Window", children=[
        _Ctrl(tab, "TabItem", children=[_Ctrl("Close", "Button")]),
        _Ctrl("scratch.md", "TabItem"),
        _Ctrl("body", "Document", children=[
            _Ctrl("Cannot find the thing I typed", "Text")]),
        *extra,
    ])


def _scan(**over):
    scan = {"tabs": ["field-notes-7.txt"], "texts": [],
            "complete": True, "visited": 14, "named": 5,
            "pruned": 3, "errors": 0, "truncated": False,
            "deadline_exceeded": False, "reason": "complete"}
    scan.update(over)
    return scan


def _win(scan=None, **over):
    win = {"title": "field-notes-7.txt - Notepad",
           "exe": "notepad.exe", "hwnd": 41,
           "class_name": "Notepad", "rect": [0, 0, 900, 700]}
    if scan is not None:
        win["tabs"] = list(scan.get("tabs") or [])
        win["texts"] = list(scan.get("texts") or [])
        win["dialog_scan"] = scan
    win.update(over)
    return win


# ------------------------------------------------ scan evidence

def test_complete_scan_no_dialog_text_is_conclusive():
    scan = harness.editor_dialog_scan(_editor_root())
    assert scan["complete"] is True
    assert scan["reason"] == "complete"
    assert scan["texts"] == []          # body phrase pruned
    assert "field-notes-7.txt" in scan["tabs"]
    assert scan["visited"] > 0 and scan["named"] >= 2
    assert harness.dialog_scan_conclusive(scan)


@pytest.mark.parametrize("wording", [
    "Cannot find C:\\old\\gone.txt",
    "We couldn\u2019t find that file",
    "Unable to locate the document",
    "The file has been moved or deleted",
    "Check the spelling and try again",
])
def test_dialog_wording_variants_captured(wording):
    root = _editor_root(extra=[_Ctrl("Pop-up", "Pane", children=[
        _Ctrl(wording, "Text"), _Ctrl("OK", "Button")])])
    scan = harness.editor_dialog_scan(root)
    assert scan["complete"] is True
    assert wording in scan["texts"]
    check = harness.stale_modal_check("modal", [_win(scan)])
    assert check.ok is False
    # Raw dialog text (a private path) never lands in evidence.
    assert "gone.txt" not in check.evidence
    assert "phrase=" in check.evidence


def test_phrase_split_across_controls_captured_as_marker():
    root = _editor_root(extra=[_Ctrl("Pop-up", "Pane", children=[
        _Ctrl("Cannot", "Text"),
        _Ctrl("find the missing file", "Text"),
        _Ctrl("OK", "Button")])])
    scan = harness.editor_dialog_scan(root)
    assert scan["texts"] == ["cannot find"]


def test_empty_tree_is_inconclusive_not_complete():
    scan = harness.editor_dialog_scan(_Ctrl("editor", "Window"))
    assert scan["complete"] is False
    assert scan["reason"] == "empty_tree"
    assert not harness.dialog_scan_conclusive(scan)


def test_unnamed_only_tree_is_not_positive_evidence():
    root = _Ctrl("editor", "Window",
                 children=[_Ctrl("", "Pane")])
    scan = harness.editor_dialog_scan(root)
    assert scan["complete"] is True
    assert not harness.dialog_scan_conclusive(scan)
    assert harness.stale_modal_check(
        "modal", [_win(scan)]).ok is None


@pytest.mark.parametrize("root,reason", [
    (object(), "no_children_api"),
    (_Ctrl("e", "Window", children_error=True),
     "root_children_error"),
])
def test_unreadable_root_inconclusive(root, reason):
    scan = harness.editor_dialog_scan(root)
    assert scan["complete"] is False
    assert scan["reason"] == reason
    assert scan["texts"] == [] and scan["tabs"] == []


def test_child_and_info_errors_make_scan_incomplete():
    root = _editor_root(extra=[
        _Ctrl("broken", "Pane", children_error=True),
        _Ctrl("ghost", "Pane", info_error=True)])
    scan = harness.editor_dialog_scan(root)
    assert scan["complete"] is False
    assert scan["reason"] == "control_errors"
    assert scan["errors"] == 2
    assert harness.stale_modal_check(
        "modal", [_win(scan)]).ok is None


def test_cap_truncation_incomplete():
    root = _Ctrl("editor", "Window", children=[
        _Ctrl(f"pane-{i}", "Pane") for i in range(30)])
    scan = harness.editor_dialog_scan(root, cap=5)
    assert scan["truncated"] is True
    assert scan["complete"] is False
    assert scan["reason"] == "cap_truncated"


def test_deadline_incomplete():
    scan = harness.editor_dialog_scan(
        _editor_root(), deadline=time.time() - 1)
    assert scan["deadline_exceeded"] is True
    assert scan["complete"] is False


def test_invalid_cap_incomplete():
    scan = harness.editor_dialog_scan(_editor_root(), cap=0)
    assert scan["complete"] is False
    assert scan["reason"] == "invalid_cap"


# --------------------------------------------------- the check

def test_conclusive_empty_scan_passes_without_leaking_tabs():
    check = harness.stale_modal_check("modal", [_win(_scan())])
    assert check.ok is True
    assert "conclusive_scans=1" in check.evidence
    assert "field-notes-7.txt" not in check.evidence


@pytest.mark.parametrize("wins", [
    [],
    [{}],
    [{"title": "News - Chrome", "exe": "chrome.exe"}],
    [{"tabs": ["field-notes-7.txt"]}],          # legacy tabs only
    [{"texts": []}],                            # empty, unscanned
    [_win()],                                   # editor, unscanned
    [_win(_scan(complete=False, reason="deadline_exceeded",
                deadline_exceeded=True))],
    [_win(_scan(complete=False, reason="cap_truncated",
                truncated=True))],
    [_win(_scan(complete=False, reason="control_errors",
                errors=1))],
    [_win(_scan(visited=0, named=0, tabs=[]))],  # forged complete
    [_win(_scan(errors=2))],                    # forged complete
    [_win(_scan(truncated=True))],              # forged complete
])
def test_inconclusive_shapes_never_pass(wins):
    assert harness.stale_modal_check("modal", wins).ok is None


def test_every_relevant_window_must_be_conclusive():
    good = _win(_scan())
    dialog = {"title": "", "exe": "notepad.exe", "hwnd": 99,
              "class_name": "#32770", "rect": [10, 10, 400, 200]}
    assert harness.stale_modal_check(
        "modal", [good, dialog]).ok is None
    dialog_scan = _scan(tabs=[], visited=4, named=3)
    dialog.update(tabs=[], texts=[], dialog_scan=dialog_scan)
    assert harness.stale_modal_check(
        "modal", [good, dialog]).ok is True


def test_scan_record_mismatch_inconclusive():
    win = _win(_scan())
    win["tabs"] = ["someone-elses.txt"]
    check = harness.stale_modal_check("modal", [win])
    assert check.ok is None
    assert "inconsistent=1" in check.evidence


def test_save_changes_text_is_not_stale_modal():
    scan = _scan(texts=["Do you want to save changes?"])
    assert harness.stale_modal_check(
        "modal", [_win(scan)]).ok is True


# ------------------------------------------------ relevance

@pytest.mark.parametrize("win,relevant", [
    ({"exe": "notepad.exe", "title": "x"}, True),
    ({"exe": "wordpad.exe", "title": "x"}, True),
    ({"exe": "anything.exe", "class_name": "#32770",
      "title": ""}, True),
    ({"exe": "applicationframehost.exe",
      "title": "field-notes-7.txt - Notepad"}, True),
    ({"exe": "", "title": "memo.rtf \u2013 WordPad"}, True),
    ({"exe": "chrome.exe",
      "title": "field-notes-7.txt - Notepad"}, False),
    ({"exe": "applicationframehost.exe", "child_exe": "chrome.exe",
      "title": "field-notes-7.txt - Notepad"}, False),
    ({"exe": "spotify.exe", "title": "Notepad"}, False),
])
def test_dialog_scan_relevance(win, relevant):
    assert harness.dialog_scan_relevant(win) is relevant


def test_refresh_scans_inconclusive_and_never_downgrades():
    good = _win(_scan())
    stale = _win(_scan(complete=False, reason="empty_tree",
                       visited=0, named=0, tabs=[]), hwnd=42)
    other = {"title": "News", "exe": "chrome.exe", "hwnd": 7}
    calls = []

    def scanner(hwnd, timeout_s):
        calls.append(hwnd)
        return _scan()

    harness.refresh_dialog_scans(
        [good, stale, other], scanner=scanner)
    assert calls == [42]               # conclusive untouched
    assert harness.stale_modal_check(
        "modal", [good, stale]).ok is True
    assert "dialog_scan" not in other


def test_refresh_scanner_failure_stays_inconclusive():
    win = _win(hwnd=43)

    def scanner(hwnd, timeout_s):
        raise RuntimeError("uia gone")

    harness.refresh_dialog_scans([win], scanner=scanner)
    assert win["dialog_scan"]["reason"] == "scanner_error"
    assert harness.stale_modal_check("modal", [win]).ok is None


# ------------------------------------------------ OCR fallback

_ANCHORS = ["field-notes-7.txt", "tok-123", "Notepad"]
_CLEAN_OCR = ("field-notes-7.txt - Notepad tok-123 "
              "kal subah library jana hai")


def test_anchored_ocr_rescues_inconclusive_scan():
    ocr = harness.ocr_modal_evidence(
        _CLEAN_OCR, anchors=_ANCHORS, min_anchors=2)
    assert ocr["conclusive_absence"] is True
    check = harness.stale_modal_check(
        "modal", [_win()], ocr=ocr, ocr_covers_relevant=True)
    assert check.ok is True
    assert "tok-123" not in check.evidence


@pytest.mark.parametrize("text", [
    None, "", "Notepad",
    "some unrelated page about cooking recipes and travel",
    "field-notes-7.txt",   # one anchor, too short
])
def test_unanchored_ocr_never_passes(text):
    ocr = harness.ocr_modal_evidence(
        text, anchors=_ANCHORS, min_anchors=2)
    assert ocr["conclusive_absence"] is False
    assert harness.stale_modal_check(
        "modal", [_win()], ocr=ocr,
        ocr_covers_relevant=True).ok is None


def test_ocr_without_coverage_assertion_never_passes():
    ocr = harness.ocr_modal_evidence(
        _CLEAN_OCR, anchors=_ANCHORS, min_anchors=2)
    assert harness.stale_modal_check(
        "modal", [_win()], ocr=ocr).ok is None


def test_ocr_cannot_cover_unproven_dialog_window():
    ocr = harness.ocr_modal_evidence(
        _CLEAN_OCR, anchors=_ANCHORS, min_anchors=2)
    dialog = {"title": "", "exe": "notepad.exe", "hwnd": 99,
              "class_name": "#32770"}
    assert harness.stale_modal_check(
        "modal", [_win(_scan()), dialog], ocr=ocr,
        ocr_covers_relevant=True).ok is None


def test_modal_shaped_ocr_fails_despite_clean_uia():
    ocr = harness.ocr_modal_evidence(
        "field-notes-7.txt - Notepad Cannot find gone.txt OK",
        anchors=_ANCHORS, min_anchors=2)
    assert ocr["dialog_shape"] is True
    assert harness.stale_modal_check(
        "modal", [_win(_scan())], ocr=ocr,
        ocr_covers_relevant=True).ok is False


def test_phrase_only_ocr_inconclusive_not_false_fail():
    ocr = harness.ocr_modal_evidence(
        "field-notes-7.txt - Notepad tok-123 notes: "
        "cannot find my keys anywhere in this long document",
        anchors=_ANCHORS, min_anchors=2)
    assert ocr["stale_phrase"] == "cannot find"
    assert ocr["dialog_shape"] is False
    assert harness.stale_modal_check(
        "modal", [_win()], ocr=ocr,
        ocr_covers_relevant=True).ok is None


def test_uia_modal_fails_despite_clean_ocr():
    scan = _scan(texts=["Cannot find C:\\old\\gone.txt"])
    ocr = harness.ocr_modal_evidence(
        _CLEAN_OCR, anchors=_ANCHORS, min_anchors=2)
    assert harness.stale_modal_check(
        "modal", [_win(scan)], ocr=ocr,
        ocr_covers_relevant=True).ok is False


def test_modal_dialog_never_counts_as_app_surface():
    dialog = {"title": "", "exe": "notepad.exe", "hwnd": 99,
              "class_name": "#32770"}
    assert harness.match_windows(
        [dialog], "", exe="notepad.exe") == []
    assert harness.find_window(
        "", "notepad.exe", wins=[dialog]) is None
    editor = {"title": "field-notes-7.txt - Notepad",
              "exe": "notepad.exe", "hwnd": 41,
              "class_name": "Notepad"}
    assert harness.match_windows(
        [dialog, editor], "", exe="notepad.exe") == [editor]

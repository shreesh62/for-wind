"""Audit surfaces10 holdouts: blind/pass-only handlers.

A swallowed failure must never read as verified success
(overlay/promo closed, pointer idle, page Play clicked,
neighbour document captured, disk content verified), and
empty-message exceptions must keep their type.  Names,
geometry and apps here are unseen; no test logic in
production.
"""
from __future__ import annotations

import contextlib
import logging
from types import SimpleNamespace

import pytest

from friday.human.perception import Element, Observation
from friday.human.surfaces import (
    DesktopSurface, SurfaceUnavailable, _discard_capture)


class EmptyBoom(Exception):
    """Pattern-less COM/UIA-shaped error: empty str(exc)."""


def raiser(exc=None):
    def _raise(*args, **kwargs):
        raise exc or EmptyBoom()
    return _raise


class FakeAudio:
    def __init__(self):
        self.actions = []

    def now_playing(self, prefer_app=""):
        return None

    def volume_control(self, action, value=""):
        return "evidence: volume set"


def make_surface(**overrides):
    kwargs = dict(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [],
        audio=FakeAudio(),
        sleeper=lambda seconds: None,
        clock=lambda: 100.0,
        pointer_guard_factory=lambda **kw:
        contextlib.nullcontext(SimpleNamespace(
            evidence="pointer restored")),
        desktop_awareness_enabled=False)
    kwargs.update(overrides)
    return DesktopSurface(**kwargs)


# ---------------------------------------------------------- capture leak

def test_discard_capture_success_and_named_leak(tmp_path, caplog):
    shot = tmp_path / "cap.png"
    shot.write_bytes(b"png")
    assert _discard_capture(str(shot)) is True
    assert not shot.exists()
    # A directory cannot be unlinked: leak is named, not erased.
    with caplog.at_level(logging.WARNING, logger="jarvis.surfaces"):
        assert _discard_capture(str(tmp_path)) is False
    # POSIX names it IsADirectoryError; Windows unlink of a
    # directory is PermissionError (WinError 5). Either way
    # the leak is named with its real OS error type.
    assert ("IsADirectoryError" in caplog.text
            or "PermissionError" in caplog.text)
    assert tmp_path.exists()


# ---------------------------------------------------------- pointer guard

def test_pointer_user_active_unknown_yields_not_seizes():
    surface = make_surface()
    surface._active_pointer_guard = SimpleNamespace(
        user_moved_now=raiser())
    assert surface._pointer_user_active() is True
    assert surface.last_pointer_error == (
        "pointer user-activity check failed: "
        "EmptyBoom (empty message)")


def test_pointer_landing_note_failure_recorded():
    surface = make_surface()
    surface._active_pointer_guard = SimpleNamespace(
        expect=raiser())
    surface._note_pointer_landing((10, 20))
    assert surface.last_pointer_error == (
        "pointer landing note failed: EmptyBoom (empty message)")


def test_command_guard_unavailable_named_in_evidence():
    surface = make_surface(
        pointer_guard_factory=raiser())
    surface._spotify_window_candidates = lambda: []
    out = surface.volume_control("set", "40")
    assert out.endswith(
        "pointer-guard unavailable: EmptyBoom (empty message) "
        "| volume set")


def test_command_guard_restore_failure_named_in_evidence():
    class BadGuard:
        evidence = ""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            raise EmptyBoom()

    surface = make_surface(
        pointer_guard_factory=lambda **kw: BadGuard())
    surface._spotify_window_candidates = lambda: []
    out = surface.volume_control("set", "40")
    assert out.endswith(
        "pointer-guard restore failed: EmptyBoom (empty message) "
        "| volume set")
    assert surface._pointer_rest is None


# ---------------------------------------------------------- overlay / promo

def test_ensure_overlay_closed_enumeration_failure_not_closed():
    surface = make_surface()
    surface._spotify_quick_search_open = False
    surface._spotify_window_candidates = raiser()
    assert surface._ensure_quick_search_closed(detect=True) is False
    assert surface._spotify_overlay_stuck is True
    assert surface.last_overlay_error == (
        "overlay window check failed: EmptyBoom (empty message)")


def test_quick_search_already_open_unknown_does_not_toggle():
    surface = make_surface()
    surface._spotify_quick_search_open = False
    surface._spotify_overlay_stuck = True
    surface._spotify_elements = raiser()
    assert surface._quick_search_already_open() is True
    assert surface._spotify_quick_search_open is True
    assert surface.last_overlay_error == (
        "quick-search open check failed: "
        "EmptyBoom (empty message)")


def test_promo_dismiss_rescan_failure_not_verified():
    surface = make_surface()
    ctrl = SimpleNamespace()
    surface._promo_dismiss_control = lambda elements: ctrl
    surface._promo_identity = lambda c: ("dismiss", None)
    surface._click_control = lambda *a, **kw: True
    surface._spotify_elements = raiser()
    surface._spotify_promo_dismiss_failed = set()
    assert surface._dismiss_spotify_promo(
        elements=[ctrl]) is False
    assert surface.last_promo_error == (
        "promo close verification scan failed: "
        "EmptyBoom (empty message)")


def test_volume_overlay_check_failure_noted_unverified():
    surface = make_surface()
    surface._ensure_quick_search_closed = raiser()
    out = surface.volume_control("set", "40")
    assert out.endswith(
        "volume set; quick-search overlay close check failed "
        "(EmptyBoom (empty message)); overlay state unverified")


# ---------------------------------------------------------- editor proof

def test_vision_verify_editor_select_failure_never_captures():
    surface = make_surface()
    surface._vision_loop = SimpleNamespace(
        reader_available=True, capture_available=True,
        ocr_available=False,
        begin_action=lambda: None)
    surface._select_exact_file_tab = raiser()
    surface._vision_gate_after = raiser(
        AssertionError("must not capture"))
    note = surface._vision_verify_editor("notes.txt", object())
    assert note == (
        "; editor visual proof skipped: exact tab selection "
        "check failed (EmptyBoom (empty message)), not "
        "capturing a neighbour document (structured exact-file "
        "proof stands)")


def test_reopen_end_state_names_empty_exception():
    surface = make_surface()
    surface._select_exact_file_tab = raiser()
    verified, note = surface._reopen_end_state("a.txt", "a.txt")
    assert verified is False
    assert note == "exact tab check failed: EmptyBoom (empty message)"


def test_select_exact_tab_patternless_iface_is_absent():
    # iface_selection_item raises empty (pattern-less row):
    # selection falls to title proof, never crashes/claims.
    surface = make_surface()

    class Patternless:
        @property
        def iface_selection_item(self):
            raise EmptyBoom()

    win = SimpleNamespace(
        window_text=lambda: "ledger.txt - Editor")
    surface._find_file_tab = lambda filename, budget_s=2.0: (
        win, Patternless())
    surface._click_control = lambda *a, **kw: True
    _win, _tab, selected = surface._select_exact_file_tab(
        "ledger.txt")
    assert selected is True
    assert _win.window_text() == "ledger.txt - Editor"


# ---------------------------------------------------------- activation

class _Info:
    def __init__(self, name, role, rect=None, rect_raises=False):
        self.name = name
        self.control_type = role
        self._rect = rect
        self._rect_raises = rect_raises

    @property
    def rectangle(self):
        if self._rect_raises:
            raise EmptyBoom()
        return self._rect


class _Rect:
    def __init__(self, left=0, top=0, width=100, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


def test_main_play_unreadable_position_never_clicked():
    surface = make_surface()
    surface._dismiss_spotify_promo = lambda deadline=None: False
    play = SimpleNamespace(element_info=_Info(
        "Play", "Button", rect_raises=True))
    title = SimpleNamespace(element_info=_Info(
        "Glass Meadow", "Text", rect=_Rect()))
    window = SimpleNamespace(
        window_text=lambda: "",
        rectangle=lambda: _Rect(0, 0, 1500, 950))
    surface._spotify_elements = (
        lambda deadline=None, cap=1200: (window, [title, play]))
    clicks = []
    surface._click_control = (
        lambda *a, **kw: clicks.append(a) or True)
    assert surface._click_main_play_button(
        query="Glass Meadow by The Ferns") is False
    assert clicks == []
    assert surface.last_click_error == (
        "page Play position unreadable: "
        "EmptyBoom (empty message)")


def test_generic_click_pattern_failure_keeps_type():
    surface = make_surface()
    calls = []
    ctrl = SimpleNamespace(
        element_info=_Info("Zebra", "Button", rect=_Rect()),
        invoke=raiser(),
        select=lambda: calls.append("select"))
    surface._win = lambda: SimpleNamespace(
        descendants=lambda: [ctrl])
    # Unknown dispatch failure = delivery uncertain: the press
    # may have landed, so no second rung repeats it; the type
    # is kept in the honest error (pattern-ladder semantics).
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.click(Element(ref="d0", name="Zebra", role="Button"))
    assert calls == []
    assert str(caught.value) == (
        "desktop element activation delivery_uncertain: "
        "invoke: EmptyBoom (empty message) "
        "rungs=['invoke:uncertain:EmptyBoom']")
    assert surface.last_click_error == (
        "invoke: EmptyBoom (empty message)")


# ---------------------------------------------------------- diagnostics

def test_window_lister_failure_distinguishable_from_empty():
    state = {"fail": True}

    def lister():
        if state["fail"]:
            raise EmptyBoom()
        return []

    surface = make_surface(window_lister=lister)
    assert surface._windows() == []
    assert surface.last_window_list_error == "EmptyBoom (empty message)"
    state["fail"] = False
    assert surface._windows() == []
    assert surface.last_window_list_error == ""


def test_ocr_fallback_empty_exception_keeps_type():
    surface = make_surface(
        ocr_fallback=SimpleNamespace(read=raiser()),
        screenshot_fn=raiser())
    obs = Observation(surface="desktop", title="App", elements=())
    assert surface._maybe_ocr_merge(obs) is obs
    assert surface.last_fallback_error == (
        "OCR fallback unavailable: EmptyBoom (empty message)")


def test_registry_save_failure_recorded(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    surface = make_surface(
        jarvis_registry_path=str(blocker / "reg.json"))
    surface._jarvis_files = {
        "a.txt": {"path": "a.txt", "sha256": "abc"}}
    surface._save_jarvis_registry()
    assert surface.last_registry_error.startswith(
        "registry save failed: FileExistsError:")


def test_cleanup_tabs_ledger_failure_recorded(tmp_path):
    surface = make_surface()
    missing = tmp_path / "gone.txt"
    surface._jarvis_files = {
        str(missing).lower(): {"path": str(missing)}}
    surface._load_jarvis_registry = lambda: None
    surface._close_tab_by_name = lambda name: True
    surface._ledger = raiser()
    assert surface.cleanup_jarvis_test_tabs() == ["gone.txt"]
    assert surface.last_cleanup_error == (
        "ledger mark-closed failed: EmptyBoom (empty message)")


# ---------------------------------------------------------- paint save name

def test_paint_save_name_set_failure_no_append_fallback(
        monkeypatch):
    import friday.motor.paint as paint_mod

    surface = make_surface()
    surface._focus_paint_window = lambda: None
    surface._paint_elements = lambda: []
    typed = []
    surface.type_text = (
        lambda element, text, **kw: typed.append(text))

    edit = SimpleNamespace(
        element_info=SimpleNamespace(name="File name:"),
        set_edit_text=raiser())
    win = SimpleNamespace(
        descendants=lambda control_type=None: [edit])
    surface._desktop = lambda: SimpleNamespace(
        windows=lambda: [win])

    def fake_run_paint(command, adapter, **kw):
        adapter.type_text("drawing.png")
        raise AssertionError("unreachable")

    monkeypatch.setattr(paint_mod, "run_paint", fake_run_paint)
    with pytest.raises(SurfaceUnavailable, match="EmptyBoom"):
        surface.paint_draw("drawing", "{}")
    assert typed == []

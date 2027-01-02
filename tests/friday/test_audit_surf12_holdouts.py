"""Audit surf12 holdouts: surfaces.py blind remainder.

Unknown must never read as clean, empty, verified or
successful: a swallowed failure names its exception type on
a ``last_*_error`` attribute (or the debug log for static
helpers), fail-closed defaults stay fail-closed, and
cancellation is never swallowed by a best-effort handler.
Names, geometry and apps here are unseen; no test logic in
production.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.human.perception import Element
from friday.human.surfaces import (
    BrowserSurface, DesktopSurface, SurfaceUnavailable,
    TaskCancelled)
from friday.windows.app_launch import WindowInfoLite


class EmptyBoom(Exception):
    """COM/UIA-shaped error: empty str(exc)."""


def raiser(exc=None):
    def _raise(*args, **kwargs):
        raise exc or EmptyBoom()
    return _raise


class FakeAudio:
    def __init__(self, media=None):
        self._media = media
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self._media

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        return "evidence: playback"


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


# ---------------------------------------------------------- inventory
def test_silent_and_pass_only_inventory():
    src = (Path(__file__).resolve().parents[2]
           / "friday" / "human" / "surfaces.py").read_text(
               encoding="utf-8")
    tree = ast.parse(src)
    lines = src.splitlines()
    handlers = [n for n in ast.walk(tree)
                if isinstance(n, ast.ExceptHandler)]
    pass_only = [h for h in handlers
                 if len(h.body) == 1
                 and isinstance(h.body[0], ast.Pass)]
    assert pass_only == []

    def silent(h):
        if any(isinstance(x, ast.Raise)
               for x in ast.walk(h)):
            return False
        text = "\n".join(lines[h.lineno - 1:h.end_lineno])
        if "_exc_note" in text or "_record_error" in text \
                or "log." in text or "logging" in text:
            return False
        if h.name and any(
                isinstance(x, ast.Name) and x.id == h.name
                for stmt in h.body for x in ast.walk(stmt)):
            return False
        return True

    remaining = [h for h in handlers if silent(h)]
    # Only typed-parse handlers stay silent: inet/ipaddress
    # parsing, finite-number/rect conversion, malformed
    # ranked-entry unpacking, genre join, OCR import probe,
    # usable-rect conversion, and _record_error's
    # logging-failure guard.  (STREXC13: surfaces _exc_note
    # now delegates to friday.exc_note, whose own str()
    # guard lives there, so 12 -> 11.)
    # +prod32-a registry absent-is-clean typed refusal
    assert len(remaining) == 14  # +prod6-d malformed-URL SSRF typed refusal
    broad = [h for h in remaining
             if h.type is not None
             and ast.unparse(h.type) == "Exception"]
    assert len(broad) == 1  # _record_error guard


# ---------------------------------------------------------- browser
class _Loc:
    def __init__(self, count=None, count_exc=None,
                 filter_exc=None):
        self._count = count
        self._count_exc = count_exc
        self._filter_exc = filter_exc
        self.clicked = False
        self.first = self

    def count(self):
        if self._count_exc is not None:
            raise self._count_exc
        return self._count

    def filter(self, has_text=None):
        if self._filter_exc is not None:
            raise self._filter_exc
        return _Loc(count=1)

    def click(self):
        self.clicked = True


def _browser(loc):
    page = SimpleNamespace(
        locator=lambda selector: loc,
        get_by_text=lambda label, exact=True: loc)
    return BrowserSurface(page=page)


def test_locator_count_unknown_is_not_exactly_one():
    loc = _Loc(count_exc=EmptyBoom())
    surface = _browser(loc)
    element = Element(ref="e1", role="button", name="Pay",
                      attrs={"selector": "#pay-9"})
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.click(element)
    assert "match count unknown" in str(caught.value)
    assert "EmptyBoom" in str(caught.value)
    assert "EmptyBoom" in surface.last_locator_error
    assert loc.clicked is False


def test_locator_label_count_unknown_refused():
    loc = _Loc(count_exc=EmptyBoom())
    surface = _browser(loc)
    element = Element(ref="e2", role="button",
                      name="Archive thread", attrs={})
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.click(element)
    assert "EmptyBoom" in str(caught.value)
    assert loc.clicked is False


def test_locator_narrowing_failure_named_in_refusal():
    loc = _Loc(count=3, filter_exc=EmptyBoom())
    surface = _browser(loc)
    element = Element(ref="e3", role="button", name="Open",
                      attrs={"selector": ".row-btn"})
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.click(element)
    assert "3 matches" in str(caught.value)
    assert "EmptyBoom" in str(caught.value)
    assert loc.clicked is False


# ---------------------------------------------------------- cancel
def test_cancel_check_unknown_stops_routine():
    surface = make_surface()
    surface.set_cancel_check(raiser())
    with pytest.raises(TaskCancelled) as caught:
        surface._check_cancelled()
    assert "cancel state unknown" in str(caught.value)
    assert "EmptyBoom" in str(caught.value)
    assert "EmptyBoom" in surface.last_cancel_check_error


def test_cancel_not_swallowed_by_fallback():
    surface = make_surface()
    called = []
    surface._spotify_via_search_box = raiser(
        TaskCancelled("cancelled by user"))
    surface._spotify_via_ctrl_k = (
        lambda query: called.append(query))
    with pytest.raises(TaskCancelled):
        surface._spotify_gui_search("unseen query")
    assert called == []


def test_gui_search_failure_recorded_then_fallback():
    surface = make_surface()
    called = []
    surface._spotify_via_search_box = raiser()
    surface._spotify_via_ctrl_k = (
        lambda query: called.append(query))
    surface._spotify_gui_search("unseen query")
    assert called == ["unseen query"]
    assert "EmptyBoom" in surface.last_media_surface_error
    assert "EmptyBoom" in surface.last_surface_error


# ---------------------------------------------------------- existence
def test_window_exists_fake_vs_unknown():
    assert DesktopSurface._window_exists(
        SimpleNamespace()) is True

    class BadSignature:
        def exists(self):
            return True
    assert DesktopSurface._window_exists(
        BadSignature()) is True

    class Gone:
        def exists(self, timeout=0):
            raise EmptyBoom()
    assert DesktopSurface._window_exists(Gone()) is False
    assert DesktopSurface._materialise(Gone()) is None
    fake = SimpleNamespace()
    assert DesktopSurface._materialise(fake) is fake


def test_record_target_clears_stale_rect():
    surface = make_surface()
    surface.last_target_rect = (10, 20, 300, 200)
    surface.last_target_title = "Previous Window"
    surface._record_target(SimpleNamespace(
        rectangle=raiser()))
    assert surface.last_target_rect is None
    assert surface.last_target_title == ""
    assert "EmptyBoom" in surface.last_open_error


# ---------------------------------------------------------- scans
class _Info:
    def __init__(self, name="Row", role="ListItem"):
        self.name = name
        self.control_type = role
        self.rectangle = SimpleNamespace(
            left=0, top=0, right=200, bottom=40,
            width=lambda: 200, height=lambda: 40)
        self.enabled = True
        self.is_password = False


class _Ctrl:
    def __init__(self, name="Row", role="ListItem",
                 kids=None, kids_exc=None):
        self.element_info = _Info(name, role)
        self._kids = kids or []
        self._kids_exc = kids_exc

    def children(self):
        if self._kids_exc is not None:
            raise self._kids_exc
        return list(self._kids)

    def window_text(self):
        return self.element_info.name


def test_collect_children_failure_is_truncated():
    surface = make_surface()
    win = _Ctrl("Host", "Window", kids_exc=EmptyBoom())
    for mode in ("dialog", "media"):
        rows, truncated = surface._collect_controls_ex(
            win, priority_mode=mode)
        assert rows == []
        assert truncated is True
    assert "EmptyBoom" in surface.last_scan_error


def test_collect_descendants_failure_is_truncated():
    surface = make_surface()
    win = SimpleNamespace(descendants=raiser())
    rows, truncated = surface._collect_controls_ex(win)
    assert rows == [] and truncated is True
    assert "EmptyBoom" in surface.last_scan_error


def test_collect_subtree_failure_is_truncated():
    surface = make_surface()
    bad = _Ctrl("Pane", "Pane", kids_exc=EmptyBoom())
    win = _Ctrl("Host", "Window", kids=[bad])
    rows, truncated = surface._collect_controls_ex(win)
    assert [r["name"] for r in rows] == ["Pane"]
    assert truncated is True
    assert "EmptyBoom" in surface.last_scan_error


def test_uia_enumerated_failure_stats_not_empty_desktop():
    surface = make_surface(desktop_factory=raiser())
    stats = {}
    out = surface._uia_windows_enumerated(
        8, None, True, "", stats)
    assert out == []
    assert stats["enumeration"] == "uia_unavailable"
    assert stats["materialise_failed"] >= 1
    assert "EmptyBoom" in surface.last_scan_error

    desktop = SimpleNamespace(windows=raiser())
    surface = make_surface(desktop_factory=lambda: desktop)
    stats = {}
    out = surface._uia_windows_enumerated(
        8, None, True, "", stats)
    assert out == []
    assert stats["enumeration"] == "uia_unavailable"
    assert "EmptyBoom" in surface.last_scan_error


def test_observe_window_failure_truncated_not_clean():
    surface = make_surface()
    surface._win = raiser()
    obs = surface.observe()
    assert obs.source == "uia-unavailable"
    assert obs.truncated is True
    assert obs.elements == ()
    assert "EmptyBoom" in surface.last_observe_error


def test_observe_dropped_row_truncated():
    surface = make_surface()
    good = _Ctrl("Save draft", "Button")

    class Bad:
        @property
        def element_info(self):
            raise EmptyBoom()
    win = _Ctrl("Editor", "Window", kids=[good, Bad()])
    win.window_text = lambda: "Editor"
    win.rectangle = lambda: SimpleNamespace(
        left=0, top=0, width=lambda: 800,
        height=lambda: 600)
    surface._win = lambda: win
    surface._maybe_ocr_merge = lambda obs: obs
    obs = surface.observe()
    assert [e.label for e in obs.elements] == ["Save draft"]
    assert obs.truncated is True
    assert "EmptyBoom" in surface.last_observe_error


# ---------------------------------------------------------- delete
def test_delete_unknown_tab_state_refused(tmp_path):
    note = tmp_path / "field-notes-9.txt"
    note.write_text("body\n", encoding="utf-8", newline="")
    surface = make_surface(
        cleanup_ledger_path=str(
            tmp_path / "desktop-cleanup-ledger.json"))
    surface._ledger().record_file(
        str(note), sha256=hashlib.sha256(
            b"body\n").hexdigest())
    surface._find_file_tab = raiser()
    result = surface.delete_jarvis_file(str(note))
    assert result["deleted"] is False
    assert "tab-state-unknown" in result["reason"]
    assert "EmptyBoom" in result["reason"]
    assert note.exists()
    assert "EmptyBoom" in surface.last_cleanup_error


# ---------------------------------------------------------- awareness
def test_awareness_modal_failure_named_in_diag(tmp_path):
    info = WindowInfoLite(
        91, "ledger-9.txt - Notepad", 7, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))
    surface = make_surface(
        window_lister=lambda: [info],
        desktop_awareness_enabled=True,
        cleanup_ledger_path=str(
            tmp_path / "desktop-cleanup-ledger.json"))
    surface._editor_modal_recovery = raiser()
    result = surface.desktop_awareness_pass(reason="open")
    assert "EmptyBoom" in result["diag"]
    assert "EmptyBoom" in result["error"]
    assert "EmptyBoom" in surface.last_awareness_error


# ---------------------------------------------------------- specs
def test_paint_invalid_spec_refused_not_default():
    surface = make_surface()
    focused = []
    surface._focus_paint_window = (
        lambda: focused.append(True))
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.paint_draw("harbour", "{not json")
    assert "invalid paint spec" in str(caught.value)
    assert "JSONDecodeError" in str(caught.value)
    assert focused == []
    assert "JSONDecodeError" in surface.last_paint_error


def test_video_invalid_spec_refused_not_default():
    surface = make_surface()
    focused = []
    surface._focus_capcut_window = (
        lambda: focused.append(True))
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.video_edit("clip", "[1, 2")
    assert "invalid video spec" in str(caught.value)
    assert focused == []
    assert "JSONDecodeError" in surface.last_capcut_error
    with pytest.raises(SurfaceUnavailable):
        surface.video_edit("clip", '["not", "object"]')


def test_capcut_scan_failure_truncated():
    surface = make_surface()
    surface._win = lambda: SimpleNamespace(
        descendants=raiser())
    elements, truncated = surface._capcut_elements()
    assert elements == [] and truncated is True
    assert "EmptyBoom" in surface.last_capcut_error


# ---------------------------------------------------------- media anchor
class _UncopyableMedia:
    title = "Unseen Harbour Song"
    artist = "The Cartographers"
    playing = True
    source_app = "unseen-player.exe"
    album = ""
    subtitle = ""
    album_artist = ""
    genres = ()

    def __copy__(self):
        raise EmptyBoom()


def test_safe_now_playing_copy_failure_clears_anchor():
    media = _UncopyableMedia()
    surface = make_surface(audio=FakeAudio(media))
    surface._last_media_state = SimpleNamespace(
        title="Older Song", artist="Someone",
        playing=False, source_app="unseen-player.exe")
    surface._last_media_at = 90.0
    surface._last_genuine_media = surface._last_media_state
    surface._last_genuine_at = 90.0
    out = surface._safe_now_playing(surface._audio)
    assert out is media
    assert surface._last_media_state is None
    assert surface._last_media_at is None
    assert surface._last_genuine_media is None
    assert "EmptyBoom" in surface.last_media_surface_error


# ---------------------------------------------------------- static helpers
def test_static_element_helpers_log_typed(caplog):
    class Bad:
        @property
        def element_info(self):
            raise EmptyBoom()

        def window_text(self):
            raise EmptyBoom()
    with caplog.at_level(logging.DEBUG,
                         logger="jarvis.surfaces"):
        assert DesktopSurface._element_name(Bad()) == ""
        assert DesktopSurface._element_role(Bad()) == ""
        assert DesktopSurface._element_rect(Bad()) is None
    assert "EmptyBoom" in caplog.text

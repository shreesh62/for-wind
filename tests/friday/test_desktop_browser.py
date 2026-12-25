"""Tests for DesktopBrowserController — operate ANY browser as a desktop app.

Mocks pyautogui and injects fake fused-perception sensors so no real
window/keyboard/screen I/O happens. Proves the duck-typed surface matches
BrowserController and that actions dispatch browser-agnostic keystrokes.
"""

from __future__ import annotations

import sys
import types

import pytest

from friday.actions.desktop_browser import DesktopBrowserController
from friday.perception.types import BoundingBox, OCRRegion, UIElement, WindowInfo


@pytest.fixture
def fake_pyautogui(monkeypatch):
    calls = {"hotkey": [], "typewrite": [], "press": [], "click": [], "scroll": []}
    mod = types.ModuleType("pyautogui")
    mod.hotkey = lambda *a: calls["hotkey"].append(a)
    mod.typewrite = lambda text, interval=0: calls["typewrite"].append(text)
    mod.press = lambda k: calls["press"].append(k)
    mod.click = lambda x, y: calls["click"].append((x, y))
    mod.scroll = lambda n: calls["scroll"].append(n)
    mod.getActiveWindow = lambda: None
    monkeypatch.setitem(sys.modules, "pyautogui", mod)
    monkeypatch.setattr("friday.actions.desktop_browser.time.sleep", lambda *_: None)
    return calls


class _FakeDesktop:
    def __init__(self, elements, window=None):
        self._elements = elements
        self._window = window or WindowInfo(title="Any App", process_name="x", pid=1)

    def get_active_window(self):
        return self._window

    def get_ui_elements(self):
        return list(self._elements)

    def get_cursor_position(self):
        return (0, 0)

    def get_focused_element(self):
        return None


class _FakeOCR:
    def __init__(self, regions):
        self._regions = regions
        self.available = True

    def extract_regions(self, image, min_confidence=None):
        return list(self._regions)


class _FakeScreen:
    def grab(self):
        return type("S", (), {"image": object(), "pixel_hash": "h"})()


class TestDuckTypedSurface:
    def test_has_browser_controller_methods(self):
        c = DesktopBrowserController()
        for attr in ("available", "start", "stop", "navigate", "search_web",
                     "read_text", "current_url", "click", "type_text", "get_links",
                     "observe_interactive", "click_index", "fill_index", "scroll",
                     "press", "screenshot_image", "viewport_size", "click_xy"):
            assert hasattr(c, attr), f"missing {attr}"


class TestAvailability:
    def test_available_true_when_pyautogui_importable(self, fake_pyautogui):
        assert DesktopBrowserController().available is True

    def test_available_does_not_require_a_titled_window(self, monkeypatch):
        # A pyautogui WITHOUT getWindowsWithTitle still yields available=True:
        # the controller acts on the active window, not a named one.
        mod = types.ModuleType("pyautogui")
        monkeypatch.setitem(sys.modules, "pyautogui", mod)
        assert DesktopBrowserController().available is True


class TestNavigate:
    def test_navigate_drives_address_bar(self, fake_pyautogui):
        c = DesktopBrowserController()
        c.start()
        res = c.navigate("https://example.com")
        assert res["ok"] is True and res["mode"] == "desktop"
        assert fake_pyautogui["hotkey"] == [("ctrl", "t"), ("ctrl", "l")]
        assert fake_pyautogui["typewrite"] == ["https://example.com"]
        assert fake_pyautogui["press"] == ["enter"]
        assert c.current_url() == "https://example.com"


class TestObserveInteractive:
    def test_uia_elements_rank_before_ocr(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop(
            [UIElement(text="Search", control_type="Edit",
                       bbox=BoundingBox(10, 20, 40, 10))]
        )
        c._ocr = _FakeOCR([OCRRegion(text="Footer", bbox=BoundingBox(5, 500, 60, 10),
                                     confidence=0.8)])
        c._screen = _FakeScreen()
        snap = c.observe_interactive()
        assert snap["ok"] is True
        assert len(snap["elements"]) == 2
        first = snap["elements"][0]
        assert first["tag"] == "uia" and first["text"] == "Search"
        assert first["editable"] is True         # Edit control is editable
        assert first["x"] == 30 and first["y"] == 25  # center of (10,20,40,10)
        assert snap["elements"][1]["tag"] == "ocr"


class TestClickSemanticFirst:
    def test_click_resolves_uia_and_clicks_center(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop(
            [UIElement(text="Login", control_type="Button",
                       bbox=BoundingBox(100, 200, 80, 20))]
        )
        c._ocr = _FakeOCR([])
        c._screen = _FakeScreen()
        res = c.click("Login")
        assert res["ok"] is True and res["source"] == "uia"
        assert (140, 210) in fake_pyautogui["click"]  # center of (100,200,80,20)

    def test_click_not_found_fails_honestly(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop([])
        c._ocr = _FakeOCR([])
        c._screen = _FakeScreen()
        res = c.click("Nonexistent")
        assert res["ok"] is False and "not found" in res["error"].lower()


class TestDesktopFallbackSafety:
    """Bridge rule (ported from the retired browser_factory):
    a failed CDP attach must never degrade to generic desktop
    control for a logged-in-profile goal, because that drives
    whatever window is foreground (possibly the wrong profile).
    """

    def _bridge(self, monkeypatch, strat):
        import friday.actions.browser_strategy as bs
        import friday.operator as op
        from friday.bridge import FridayBridge
        monkeypatch.setattr(bs, "resolve_browser_strategy",
                            lambda *a, **k: strat)
        bridge = FridayBridge()
        bridge._get_browser_controller = lambda strategy=None: None
        bridge._last_browser_error = "cdp unavailable"
        seen = {}

        class _Outcome:
            completed = True
            summary = "done"
            requirements_met = 1
            requirements_total = 1
            created_files = []
            # Bridge claims Completed only with verified counts
            # (0/0 is Partial); a completed fake must carry them.
            requirements_total = 1
            requirements_met = 1

        class _Operator:
            def __init__(self, **kw):
                seen.update(kw)
            def run(self, text):
                return _Outcome()
        monkeypatch.setattr(op, "Operator", _Operator)
        return bridge, seen

    def test_session_goal_cdp_failure_refuses_desktop(self, monkeypatch):
        from friday.actions.browser_strategy import (
            BrowserMode, BrowserStrategy)
        strat = BrowserStrategy(mode=BrowserMode.CDP_LAUNCH,
                                reason="closed",
                                needs_user_session=True)
        bridge, seen = self._bridge(monkeypatch, strat)
        out = bridge._execute_multi_step("open my gmail", None)
        assert out.startswith("Partial:")
        assert "wrong browser or profile" in out
        assert seen == {}  # operator never ran on a substitute

    def test_dedicated_goal_cdp_failure_refuses_desktop(
            self, monkeypatch):
        from friday.actions.browser_strategy import (
            BrowserMode, BrowserStrategy)
        strat = BrowserStrategy(mode=BrowserMode.CDP_DEDICATED,
                                reason="explicit fallback",
                                needs_user_session=False,
                                is_dedicated_fallback=True)
        bridge, seen = self._bridge(monkeypatch, strat)
        out = bridge._execute_multi_step("open a page", None)
        assert out.startswith("Partial:")
        assert seen == {}

    def test_public_goal_cdp_failure_may_use_desktop(
            self, monkeypatch):
        from friday.actions.browser_strategy import (
            BrowserMode, BrowserStrategy)
        strat = BrowserStrategy(mode=BrowserMode.CDP_LAUNCH,
                                reason="closed",
                                needs_user_session=False)
        bridge, seen = self._bridge(monkeypatch, strat)
        out = bridge._execute_multi_step("open example page", None)
        assert out.startswith("Completed:")
        assert seen["browser_strategy"].mode == \
            BrowserMode.DESKTOP_CONTROL


class TestSearch:
    def test_search_opens_tab_and_reads_screen(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop([UIElement(text="results", control_type="Text",
                                             bbox=BoundingBox(0, 0, 10, 10))])
        c._ocr = _FakeOCR([])
        c._screen = _FakeScreen()
        c.start()
        res = c.search_web("best laptop")
        assert res["ok"] is True and res["engine"] == "omnibox"
        assert fake_pyautogui["hotkey"] == [("ctrl", "t")]
        assert fake_pyautogui["typewrite"] == ["best laptop"]
        assert fake_pyautogui["press"] == ["enter"]


class TestKeyboardAndScroll:
    def test_press_single_key(self, fake_pyautogui):
        c = DesktopBrowserController()
        c.start()
        assert c.press("enter")["ok"] is True
        assert fake_pyautogui["press"] == ["enter"]
        assert fake_pyautogui["hotkey"] == []

    def test_press_combo_uses_hotkey(self, fake_pyautogui):
        c = DesktopBrowserController()
        c.start()
        assert c.press("ctrl+l")["ok"] is True
        assert fake_pyautogui["hotkey"] == [("ctrl", "l")]
        assert fake_pyautogui["press"] == []

    def test_scroll_down_uses_negative_wheel(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop([])
        c._ocr = _FakeOCR([])
        c._screen = _FakeScreen()
        res = c.scroll("down", amount=600)
        assert res["ok"] is True
        assert fake_pyautogui["scroll"] == [-600]

    def test_type_text_types(self, fake_pyautogui):
        c = DesktopBrowserController()
        c.start()
        res = c.type_text("hello")
        assert res["ok"] is True
        assert fake_pyautogui["typewrite"] == ["hello"]


class TestIndexOps:
    def test_click_index_clicks_at_coords(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop([])
        c._ocr = _FakeOCR([])
        c._screen = _FakeScreen()
        els = [{"index": 0, "text": "Compose", "x": 30, "y": 25}]
        res = c.click_index(0, els)
        assert res["ok"] is True
        assert fake_pyautogui["click"] == [(30, 25)]

    def test_click_index_unknown_index_errors(self):
        c = DesktopBrowserController()
        res = c.click_index(99, [{"index": 0, "text": "x", "x": 1, "y": 1}])
        assert res["ok"] is False and "no element index" in res["error"]

    def test_fill_index_types_value(self, fake_pyautogui):
        c = DesktopBrowserController()
        c._desktop = _FakeDesktop([])
        c._ocr = _FakeOCR([])
        c._screen = _FakeScreen()
        els = [{"index": 0, "text": "Search", "x": 10, "y": 10}]
        res = c.fill_index(0, "query", els)
        assert res["ok"] is True
        assert fake_pyautogui["typewrite"] == ["query"]
        assert fake_pyautogui["click"] == [(10, 10)]


class TestViewportAndUrl:
    def test_viewport_size_from_active_window(self, monkeypatch):
        mod = types.ModuleType("pyautogui")
        mod.getActiveWindow = lambda: type("W", (), {"width": 1600, "height": 900})()
        monkeypatch.setitem(sys.modules, "pyautogui", mod)
        vs = DesktopBrowserController().viewport_size()
        assert vs == {"width": 1600, "height": 900, "ok": True,
                      "partial": True, "estimated": False,
                      "device_pixel_ratio": 1.0,
                      "perception_error":
                          "device_pixel_ratio unknown"}

    def test_current_url_defaults_empty(self):
        assert DesktopBrowserController().current_url() == ""

    def test_get_links_empty_without_dom(self):
        assert DesktopBrowserController().get_links() == []

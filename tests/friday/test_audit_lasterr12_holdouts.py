"""Audit lasterr12 holdouts: sticky last_error / partial semantics.

Semantics under test (desktop + perception browser + browser controller):
clean success clears a stale error, failure sets a typed error, partial
success retains a typed partial reason, and unknown is never empty/clean.
No real browser, window, or network is touched.
"""
from __future__ import annotations

import asyncio
import io
import sys
import threading
import types

import pytest

from friday.actions.browser_controller import BrowserController
from friday.actions.desktop_browser import DesktopBrowserController
from friday.perception.browser import BrowserPerception


class EmptyError(RuntimeError):
    def __str__(self):
        return ""


# --------------------------------------------------------------- controller

class FakeLocator:
    def __init__(self, page):
        self._page = page
        self.first = self

    async def count(self):
        if self._page.count_error:
            raise self._page.count_error
        return self._page.count_value

    async def click(self, **k):
        self._page.clicked = True

    async def fill(self, value, **k):
        self._page.filled = value

    async def input_value(self, **k):
        if self._page.input_value_error:
            raise self._page.input_value_error
        return self._page.input_value

    async def scroll_into_view_if_needed(self, **k):
        pass

    async def set_input_files(self, files, **k):
        self._page.uploaded = files


class FakeKeyboard:
    def __init__(self, page):
        self._page = page

    async def press(self, key):
        if self._page.key_error:
            raise self._page.key_error
        self._page.keys.append(key)

    async def type(self, text, **k):
        self._page.typed.append(text)


class FakeMouse:
    def __init__(self, page):
        self._page = page

    async def click(self, x, y):
        self._page.mouse_clicks.append((x, y))


class FakePage:
    def __init__(self, **kw):
        self._url = kw.get("url", "https://example.test/")
        self.url_error = kw.get("url_error")
        self.viewport_size = kw.get("viewport_size")
        self.evaluate_value = kw.get("evaluate_value", "")
        self.evaluate_error = kw.get("evaluate_error")
        self.evaluate_errors = list(kw.get("evaluate_errors") or [])
        self.links_value = kw.get("links_value", [])
        self.links_error = kw.get("links_error")
        self.title_value = kw.get("title_value", "Title")
        self.title_error = kw.get("title_error")
        self.goto_error = kw.get("goto_error")
        self.wait_error = kw.get("wait_error")
        self.load_state_error = kw.get("load_state_error")
        self.count_value = kw.get("count_value", 1)
        self.count_error = kw.get("count_error")
        self.input_value = kw.get("input_value", "")
        self.input_value_error = kw.get("input_value_error")
        self.key_error = kw.get("key_error")
        self.bring_error = kw.get("bring_error")
        self.on_error = kw.get("on_error")
        self.screenshot_error = kw.get("screenshot_error")
        self.screenshot_value = kw.get("screenshot_value", b"not-a-png")
        self.clicked = False
        self.filled = None
        self.uploaded = None
        self.keys = []
        self.typed = []
        self.mouse_clicks = []
        self.keyboard = FakeKeyboard(self)
        self.mouse = FakeMouse(self)
        self.dialog_handler = None

    @property
    def url(self):
        if self.url_error:
            raise self.url_error
        return self._url

    @url.setter
    def url(self, value):
        self._url = value

    async def evaluate(self, script, *a):
        if self.evaluate_errors:
            err = self.evaluate_errors.pop(0)
            if err:
                raise err
        if self.evaluate_error:
            raise self.evaluate_error
        # Settle signature scripts get a real signature shape;
        # every other script gets the configured value.
        if isinstance(script, str) and "readyState" in script:
            return [self._url, "complete", "Title", 10, 5, 0, 0]
        if isinstance(script, str) and "activeElement" in script \
                and "getBoundingClientRect" in script:
            return []
        if isinstance(script, str) and "scrollX" in script:
            return [0, 0]
        return self.evaluate_value

    async def eval_on_selector_all(self, selector, script):
        if self.links_error:
            raise self.links_error
        return self.links_value

    async def title(self):
        if self.title_error:
            raise self.title_error
        return self.title_value

    async def goto(self, url, **k):
        if self.goto_error:
            raise self.goto_error
        self._url = url

    async def wait_for_timeout(self, ms):
        if self.wait_error:
            raise self.wait_error

    async def wait_for_load_state(self, state, **k):
        if self.load_state_error:
            raise self.load_state_error

    def get_by_text(self, text, **k):
        return FakeLocator(self)

    def get_by_role(self, role, **k):
        return FakeLocator(self)

    def locator(self, selector):
        return FakeLocator(self)

    async def bring_to_front(self):
        if self.bring_error:
            raise self.bring_error

    def on(self, event, handler):
        if self.on_error:
            raise self.on_error
        self.dialog_handler = handler

    def is_closed(self):
        return False

    async def screenshot(self, **k):
        if self.screenshot_error:
            raise self.screenshot_error
        return self.screenshot_value


def make_controller(page=None, context=None):
    c = BrowserController()
    c._thread = threading.Thread(target=c._run_loop, daemon=True)
    c._thread.start()
    for _ in range(100):
        if c._loop is not None:
            break
        threading.Event().wait(0.01)
    c._started = True
    c._page = page if page is not None else FakePage()
    c._context = context
    return c


@pytest.fixture
def controller():
    made = []

    def factory(page=None, context=None):
        c = make_controller(page, context)
        made.append(c)
        return c

    yield factory
    for c in made:
        c.stop()


def test_controller_clean_success_clears_stale(controller):
    page = FakePage(evaluate_error=EmptyError())
    browser_c = controller(page)
    assert browser_c.read_text() == "" and "EmptyError" in browser_c.last_error
    page.evaluate_error = None
    page.evaluate_value = ""
    assert browser_c.read_text() == "" and browser_c.last_error is None  # known empty

    page.links_error = EmptyError()
    assert browser_c.get_links() == [] and "EmptyError" in browser_c.last_error
    page.links_error = None
    assert browser_c.get_links() == [] and browser_c.last_error is None

    page.url_error = EmptyError()
    assert browser_c.current_url() == "" and "EmptyError" in browser_c.last_error
    page.url_error = None
    assert browser_c.current_url() and browser_c.last_error is None


def test_controller_dict_failure_sets_error_not_cleared(controller, tmp_path):
    c = controller(FakePage())
    c._error = "stale"
    res = c.click_index(9, [])
    assert res["ok"] is False and "no element" in c.last_error

    c._context = types.SimpleNamespace(pages=[c._page])
    res = c.switch_tab(3)
    assert res["ok"] is False and "out of range" in c.last_error

    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    page = FakePage(count_value=0)
    c2 = controller(page)
    res = c2.upload_file(str(f))
    assert res["ok"] is False and "no file input" in c2.last_error

    page2 = FakePage(evaluate_error=EmptyError(),
                     links_error=EmptyError())
    c3 = controller(page2)
    res = c3.search_web("q")
    assert res["ok"] is False and "EmptyError" in c3.last_error
    # next clean success clears the dict-failure error
    page2.evaluate_error = None
    page2.links_error = None
    page2.evaluate_value = "results"
    assert c3.search_web("q")["ok"] is True and c3.last_error is None


def test_controller_early_failure_sets_error(controller, monkeypatch):
    monkeypatch.setattr(
        "friday.safety.web_fetch.resolved_private_refusal",
        lambda url, resolver=None: "refused: private target")
    c = controller(FakePage())
    res = c.navigate("https://example.test/")
    assert res["ok"] is False and "refused" in c.last_error

    res = c.upload_file("/no/such/file-xyz.txt")
    assert res["ok"] is False and "file not found" in c.last_error

    res = c.download_file(4, [])
    assert res["ok"] is False and "no element" in c.last_error


def test_controller_partial_success_retains_typed_reason(controller,
                                                         monkeypatch):
    monkeypatch.setattr(
        "friday.safety.web_fetch.resolved_private_refusal",
        lambda url, resolver=None: None)
    # settle failure after a landed click
    page = FakePage(wait_error=EmptyError())
    c = controller(page)
    res = c.click("Go")
    assert res["ok"] is True and res["settle_error"] == "EmptyError (empty message)"
    assert c.last_error and "EmptyError" in c.last_error
    page.wait_error = None
    assert c.click("Go")["ok"] is True and c.last_error is None

    # title unknown after landed navigation
    page2 = FakePage(title_error=EmptyError(), evaluate_value=5)
    c2 = controller(page2)
    res = c2.navigate("https://example.test/x")
    assert res["ok"] is True and "EmptyError" in c2.last_error

    # hydration poll failure is named, not silently clean
    page3 = FakePage(evaluate_error=EmptyError())
    c3 = controller(page3)
    res = c3.navigate("https://example.test/y")
    assert res["ok"] is True and res.get("hydration_error") == "EmptyError (empty message)"
    assert c3.last_error and "EmptyError" in c3.last_error

    # one search read unknown -> partial retained
    page4 = FakePage(evaluate_error=EmptyError(),
                     links_value=[{"text": "x", "href": "https://x.test"}])
    c4 = controller(page4)
    res = c4.search_web("q")
    assert res["ok"] is True and res["partial"] is True
    assert c4.last_error and "EmptyError" in c4.last_error

    # unsettled observe / press
    page5 = FakePage(load_state_error=EmptyError(), evaluate_value=[])
    c5 = controller(page5)
    assert c5.observe_interactive()["settled"] is False
    assert c5.last_error and "EmptyError" in c5.last_error
    assert c5.press("Enter")["settled"] is False
    assert c5.last_error and "EmptyError" in c5.last_error
    page5.load_state_error = None
    assert c5.press("Enter")["ok"] is True and c5.last_error is None


def test_controller_fill_and_tabs_partial(controller):
    els = [{"index": 0, "text": "Name", "tag": "input",
            "selector": "#n", "x": 1, "y": 1}]
    page = FakePage(input_value_error=EmptyError())
    c = controller(page)
    res = c.fill_index(0, "hello", els)
    assert res["ok"] is True and res["verify_error"] == "EmptyError (empty message)"
    assert c.last_error and "EmptyError" in c.last_error

    page2 = FakePage(input_value="other")
    c2 = controller(page2)
    res = c2.fill_index(0, "hello", els)
    assert res["verified"] is False
    assert c2.last_error and "verified" in c2.last_error

    good = FakePage(url="https://a.test/", title_value="A")
    bad = FakePage(url="https://b.test/", title_error=EmptyError())
    ctx = types.SimpleNamespace(pages=[good, bad])
    c3 = controller(good, context=ctx)
    tabs = c3.list_tabs()
    assert tabs[1]["title_error"] == "EmptyError (empty message)"
    assert c3.last_error and "EmptyError" in c3.last_error
    bad.title_error = None
    assert c3.list_tabs() and c3.last_error is None


def test_controller_list_tabs_no_context_unknown_vs_no_tabs(controller):
    c = controller(FakePage(), context=None)
    assert c.list_tabs() == []
    assert c.last_error and "unknown" in c.last_error
    ctx = types.SimpleNamespace(pages=[])
    c2 = controller(FakePage(), context=ctx)
    assert c2.list_tabs() == [] and c2.last_error is None


def test_controller_switch_dialog_attach_partial(controller):
    target = FakePage(url="https://b.test/", on_error=EmptyError())
    ctx = types.SimpleNamespace(pages=[FakePage(), target])
    c = controller(FakePage(), context=ctx)
    res = c.switch_tab(1)
    assert res["ok"] is True and res["dialog_handler"] is False
    assert c.last_error and "EmptyError" in c.last_error


def test_controller_locate_failure_fallback_partial(controller):
    els = [{"index": 0, "text": "Go", "tag": "button",
            "selector": "#go", "x": 5, "y": 400}]
    page = FakePage(count_error=EmptyError(), evaluate_value=0)
    c = controller(page)
    res = c.click_index(0, els)
    assert res["ok"] is True and res["method"] == "coords"
    assert "EmptyError" in res.get("locator_error", "")
    assert c.last_error and "EmptyError" in c.last_error


def test_controller_start_stop_clearing_semantics(controller, monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    c = BrowserController()
    c._error = "stale connect failure"

    async def clean_connect():
        return None
    c._connect = clean_connect
    assert c.start() is True and c.last_error is None
    # already-started is a no-op: it must not erase a later failure
    c._error = "later failure"
    assert c.start() is True and c.last_error == "later failure"
    # an actual stop is a clean success and clears
    assert c.stop() == {"ok": True, "error": None}
    assert c.last_error is None
    # a no-op stop must not erase the diagnostic it never addressed
    c._error = "cleanup failure diagnostic"
    assert c.stop() == {"ok": True, "error": None}
    assert c.last_error == "cleanup failure diagnostic"

    # partial recorded during connect (e.g. dialog attach) is retained
    c2 = BrowserController()
    c2._error = "stale"

    async def partial_connect():
        c2._error = "dialog handler attach failed: EmptyError"
    c2._connect = partial_connect
    assert c2.start() is True
    assert "dialog handler" in c2.last_error
    c2.stop()


def test_controller_dialog_partial_then_clean(controller):
    page = FakePage()
    c = controller(page)
    assert c._attach_dialog_handler(page) is True

    class Dialog:
        # Alert is the accept path (confirm/prompt are
        # dismissed by design, never a blind Yes): a failed
        # accept with a working dismiss is the partial.
        type = "alert"
        message = "sure?"

        def __init__(self, accept_error=None):
            self.accept_error = accept_error

        async def accept(self):
            if self.accept_error:
                raise self.accept_error

        async def dismiss(self):
            pass

    asyncio.run(page.dialog_handler(Dialog(accept_error=EmptyError())))
    assert c.last_dialog()["handled"] is True
    assert c.last_error and "EmptyError" in c.last_error
    asyncio.run(page.dialog_handler(Dialog()))
    assert c.last_dialog()["handled"] is True
    assert c.last_error is None


def test_controller_screenshot_and_viewport_recovery(controller):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 3)).save(buf, format="PNG")
    page = FakePage(screenshot_error=EmptyError())
    c = controller(page)
    assert c.screenshot_image() is None and "EmptyError" in c.last_error
    page.screenshot_error = None
    page.screenshot_value = buf.getvalue()
    assert c.screenshot_image() is not None and c.last_error is None

    page2 = FakePage(evaluate_error=EmptyError())
    c2 = controller(page2)
    assert c2.viewport_size()["estimated"] is True
    assert "EmptyError" in c2.last_error
    page2.evaluate_error = None
    page2.evaluate_value = {"w": 1200, "h": 700, "dpr": 1}
    vs = c2.viewport_size()
    assert vs["ok"] is True and c2.last_error is None


def test_controller_malformed_links_partial(controller):
    page = FakePage(links_value=[
        {"text": "ok", "href": "https://x.test"}, "junk", 42])
    c = controller(page)
    links = c.get_links()
    assert links == [{"text": "ok", "href": "https://x.test"}]
    assert c.last_error and "malformed" in c.last_error


# ------------------------------------------------------------------ desktop

@pytest.fixture
def fake_pyautogui(monkeypatch):
    calls = {"hotkey": [], "typewrite": [], "press": [], "click": []}
    mod = types.ModuleType("pyautogui")
    mod.hotkey = lambda *a: calls["hotkey"].append(a)
    mod.typewrite = lambda text, interval=0: calls["typewrite"].append(text)
    mod.press = lambda k: calls["press"].append(k)
    mod.click = lambda x, y: calls["click"].append((x, y))
    mod.scroll = lambda n: None
    mod.getActiveWindow = lambda: None
    monkeypatch.setitem(sys.modules, "pyautogui", mod)
    monkeypatch.setattr(
        "friday.actions.desktop_browser.time.sleep", lambda *_: None)
    return calls


class GoodWindow:
    isMinimized = False
    isActive = True
    title = "Win"
    left, top, width, height = 0, 0, 800, 600

    def activate(self):
        pass

    def restore(self):
        pass


def _ws(text="", sensor_errors=None, elements=None):
    ui = []
    if text:
        ui = [types.SimpleNamespace(
            text=text, enabled=True, visible=True,
            is_offscreen=False)]
    return types.SimpleNamespace(
        browser_elements=[], ui_elements=elements if elements is not None else ui,
        ocr_regions=[], all_text=text,
        active_window=types.SimpleNamespace(
            title="Win", isActive=True),
        sensor_errors=list(sensor_errors or []),
        find_browser_element=lambda *a, **k: None,
        find_ui_element=lambda *a, **k: None,
        find_ocr_text=lambda *a, **k: None)


def _patch_observe(monkeypatch, sequence):
    import friday.perception.active_window as aw
    items = list(sequence)

    def fake_observe(**k):
        item = items.pop(0) if len(items) > 1 else items[0]
        if isinstance(item, BaseException):
            raise item
        return item
    monkeypatch.setattr(aw, "observe_active_window", fake_observe)


def _desktop(window=None):
    c = DesktopBrowserController()
    c._started = True
    c._window = window if window is not None else GoodWindow()
    return c


def test_desktop_available_and_start_clearing(fake_pyautogui, monkeypatch):
    c = DesktopBrowserController()
    c._last_error = "stale perception failure"
    # An availability probe addressed nothing: it must not
    # erase a prior diagnostic.
    assert c.available is True
    assert c.last_error == "stale perception failure"

    mod = sys.modules["pyautogui"]
    mod.getActiveWindow = lambda: GoodWindow()
    c._last_error = "stale"
    assert c.start() is True and c.last_error is None
    assert c._foreground_verified is True

    # no window captured: current reason overwrites the stale
    # one (fresh controller: re-starting a captured window
    # must not swap identity to whatever is foreground now)
    mod.getActiveWindow = lambda: None
    c2 = DesktopBrowserController()
    c2._last_error = "stale unrelated"
    assert c2.start() is True
    assert "none captured" in c2.last_error
    assert c2._foreground_verified is False

    mod.getActiveWindow = lambda: (_ for _ in ()).throw(EmptyError())
    c3 = DesktopBrowserController()
    c3._last_error = "stale unrelated"
    assert c3.start() is True
    assert "EmptyError" in c3.last_error


def test_desktop_stop_semantics(fake_pyautogui):
    c = _desktop()
    c._last_error = "stale"
    c._read_unknown = True
    c._last_url = "https://x.test/"
    assert c.stop() == {"ok": True, "error": None}
    assert c.last_error is None and c._read_unknown is False
    # after stop the url is unknown again, not a known current url
    assert c.current_url() == ""
    assert c.last_error and "unknown" in c.last_error
    # no-op stop retains the diagnostic
    assert c.stop() == {"ok": True, "error": None}
    assert c.last_error and "unknown" in c.last_error


def test_desktop_action_success_clears_failure_sets(fake_pyautogui):
    c = _desktop()
    c._last_error = "stale"
    res = c.navigate("https://x.test/")
    assert res["ok"] is True and c.last_error is None
    assert c.current_url() == "https://x.test/" and c.last_error is None

    c._last_error = "stale"
    assert c.type_text("hi")["ok"] is True and c.last_error is None
    c._last_error = "stale"
    assert c.press("enter")["ok"] is True and c.last_error is None

    mod = sys.modules["pyautogui"]
    mod.typewrite = lambda *a, **k: (_ for _ in ()).throw(EmptyError())
    res = c.type_text("hi")
    assert res["ok"] is False and res["error"] == "EmptyError (empty message)"
    assert c.last_error and "EmptyError" in c.last_error


def test_desktop_foreground_unverified_partial_retained(fake_pyautogui):
    c = DesktopBrowserController()
    c._started = True
    c._window = None
    c._last_error = "stale unrelated"
    res = c.type_text("hi")
    assert res["ok"] is True and res["foreground_verified"] is False
    assert c.last_error and "foreground unverified" in c.last_error
    assert "stale" not in c.last_error


def test_desktop_current_url_and_links_unknown(fake_pyautogui):
    c = DesktopBrowserController()
    assert c.current_url() == ""
    assert c.last_error and "unknown" in c.last_error
    assert c.get_links() == [] and c.links_supported is False
    assert c.last_error and "unsupported" in c.last_error

    # navigated in an unverified window: last url is returned
    # (duck-typed contract) but flagged unverified, never clean
    c2 = DesktopBrowserController()
    c2._started = True
    c2._window = None
    assert c2.navigate("https://x.test/")["ok"] is True
    assert c2.current_url() == "https://x.test/"
    assert c2.last_error and "unverified" in c2.last_error


def test_desktop_read_text_sensor_partial_vs_blank(fake_pyautogui,
                                                   monkeypatch):
    browser_c = _desktop()
    _patch_observe(monkeypatch, [_ws("", ["UIA failed: EmptyError"])])
    browser_c._last_error = "stale"
    assert browser_c.read_text() == ""
    assert browser_c._read_unknown is True
    assert "EmptyError" in browser_c.last_error and "stale" not in browser_c.last_error

    # text observed despite a failed sensor: known text, partial error
    _patch_observe(monkeypatch, [_ws("hello", ["OCR failed: EmptyError"])])
    assert browser_c.read_text() == "hello"
    assert browser_c._read_unknown is False
    assert "EmptyError" in browser_c.last_error

    # clean blank is known-empty and clears
    _patch_observe(monkeypatch, [_ws("")])
    assert browser_c.read_text() == ""
    assert browser_c._read_unknown is False and browser_c.last_error is None


def test_desktop_observe_partial_and_malformed(fake_pyautogui, monkeypatch):
    c = _desktop()
    el = types.SimpleNamespace(
        bbox=types.SimpleNamespace(
            center=(10, 10), width=40, height=20),
        control_type="Button", text="Go", automation_id="",
        confidence=0.9, enabled=True, visible=True,
        is_offscreen=False)
    no_bbox = types.SimpleNamespace(
        bbox=None, control_type="Button", text="Ghost",
        automation_id="", confidence=0.5)
    _patch_observe(monkeypatch, [
        _ws(elements=[el, no_bbox], sensor_errors=["OCR failed: EmptyError"])])
    c._last_error = "stale"
    snap = c.observe_interactive()
    assert snap["ok"] is True and len(snap["elements"]) == 1
    assert snap["foreground_verified"] is True
    assert snap["partial"] is True
    assert "EmptyError" in snap["perception_error"]
    assert c.last_error and "EmptyError" in c.last_error

    _patch_observe(monkeypatch, [_ws(elements=[el])])
    c._last_url = "https://x.test/"
    c._url_known = True
    c._url_verified = True
    snap = c.observe_interactive()
    assert snap["ok"] is True and snap["partial"] is False
    assert snap["url"] == "https://x.test/"
    assert c.last_error is None

    bad = _ws(elements=[types.SimpleNamespace(
        bbox=types.SimpleNamespace(center=("x", None)),
        control_type="Button", text="Go", automation_id="",
        confidence="high")])
    _patch_observe(monkeypatch, [bad])
    snap = c.observe_interactive()
    # malformed element dropped: partial list, never a clean empty one
    assert snap["ok"] is True and snap["elements"] == []
    assert snap["partial"] is True and snap["dropped_elements"] == 1
    assert c.last_error and "dropped" in c.last_error


def test_desktop_click_not_found_and_partial(fake_pyautogui, monkeypatch):
    c = _desktop()
    _patch_observe(monkeypatch, [_ws("")])
    c._last_error = "stale"
    res = c.click("Missing")
    assert res["ok"] is False and "not found" in res["error"]
    assert c.last_error and "not found" in c.last_error
    assert "stale" not in c.last_error

    _patch_observe(monkeypatch, [_ws("", ["UIA failed: EmptyError"])])
    res = c.click("Missing")
    assert res["ok"] is False and "EmptyError" in res["error"]
    assert c.last_error and "EmptyError" in c.last_error


def test_desktop_composite_before_unknown_retained(fake_pyautogui,
                                                   monkeypatch):
    c = _desktop()
    _patch_observe(monkeypatch, [
        _ws("", ["UIA failed: EmptyError"]), _ws("after")])
    res = c.click_index(0, [{"index": 0, "text": "Go", "x": 5, "y": 5}])
    assert res["ok"] is True and res["changed_unknown"] is True
    assert c.last_error and "EmptyError" in c.last_error

    _patch_observe(monkeypatch, [_ws("same"), _ws("same")])
    c._last_error = "stale"
    res = c.scroll("down")
    assert res["ok"] is True and res["scrolled_unknown"] is False
    assert c.last_error is None


def test_desktop_fill_verified_semantics(fake_pyautogui, monkeypatch):
    c = _desktop()
    els = [{"index": 0, "text": "Search", "x": 10, "y": 10}]
    _patch_observe(monkeypatch, [_ws("nothing here")])
    res = c.fill_index(0, "query", els)
    assert res["ok"] is True and res["verified"] is False
    assert c.last_error and "verified" in c.last_error

    _patch_observe(monkeypatch, [_ws("prefix query suffix")])
    c._last_error = "stale"
    res = c.fill_index(0, "query", els)
    assert res["verified"] is True and c.last_error is None


def test_desktop_search_partial_current_reason(fake_pyautogui, monkeypatch):
    c = _desktop()
    _patch_observe(monkeypatch, [_ws("", ["OCR failed: EmptyError"])])
    c._last_error = "stale unrelated"
    res = c.search_web("q")
    assert res["ok"] is True and res["partial"] is True
    assert "EmptyError" in res["text_error"]
    assert c.last_error and "EmptyError" in c.last_error

    _patch_observe(monkeypatch, [_ws("results")])
    res = c.search_web("q")
    # Text is clean and current; the result stays partial
    # only because DOM links are unsupported on this
    # controller (links_error), never as stale text error.
    assert res["partial"] is True and "links_error" in res
    assert "text_error" not in res and c.last_error is None


def test_desktop_screenshot_viewport_recovery(fake_pyautogui):
    c = _desktop()
    c._screen = types.SimpleNamespace(
        grab=lambda: (_ for _ in ()).throw(EmptyError()))
    assert c.screenshot_image() is None and "EmptyError" in c.last_error
    shot = object()
    c._screen = types.SimpleNamespace(grab=lambda: shot)
    assert c.screenshot_image() is shot and c.last_error is None

    mod = sys.modules["pyautogui"]
    mod.getActiveWindow = lambda: (_ for _ in ()).throw(EmptyError())
    assert c.viewport_size()["estimated"] is True
    assert "EmptyError" in c.last_error
    mod.getActiveWindow = lambda: GoodWindow()
    vs = c.viewport_size()
    assert vs["ok"] is True and c.last_error is None


# --------------------------------------------------------------- perception

class Cache:
    def __init__(self, summary=None, exc=None):
        self.summary = summary
        self.exc = exc

    def get_browser_summary(self):
        if self.exc:
            raise self.exc
        return self.summary


def test_perception_summary_unknown_then_clean_clears():
    cache = Cache(exc=EmptyError())
    p = BrowserPerception(cache)
    assert p.available is False and p.summary_known is False
    assert "EmptyError" in p.last_error
    cache.exc = None
    cache.summary = {"url": "https://x.test/", "title": "X"}
    assert p.available is True and p.summary_known is True
    assert p.last_error is None
    assert p.get_current_url() == "https://x.test/"
    assert p.last_error is None

    # None summary / no cache are unknown with a reason, never clean
    p2 = BrowserPerception(Cache(summary=None))
    assert p2.get_hints() == {} and p2.summary_known is False
    assert p2.last_error and "unknown" in p2.last_error
    p3 = BrowserPerception(None)
    assert p3.available is False and p3.summary_known is False
    assert p3.last_error and "unknown" in p3.last_error
    assert p3.get_visible_elements() == [] and p3.dropped_elements == 0


def test_perception_elements_partial_accumulates_then_clears():
    cache = Cache(summary={
        "url": "https://x.test/",
        "elements": [
            {"tag": "button", "text": "Go", "bbox": "abcd"},
            "not-a-dict",
            {"tag": "a", "text": "Link", "bbox": [1, 2, 3, 4]},
        ],
        "links": "not-a-list",
        "buttons": ["Submit", 42],
        "inputs": [{"placeholder": "q"}, "junk"],
    })
    p = BrowserPerception(cache)
    els = p.get_visible_elements()
    assert [e.text for e in els] == ["Go", "Link", "Submit", "q"]
    # dom non-dict + malformed button + malformed input
    assert p.dropped_elements == 3
    for fragment in ("bbox", "links", "buttons", "inputs"):
        assert fragment in p.last_error, p.last_error

    cache.summary = {"url": "https://x.test/", "elements": [],
                     "links": [], "buttons": [], "inputs": []}
    assert p.get_visible_elements() == []
    assert p.dropped_elements == 0 and p.last_error is None

    # unknown summary resets the dropped count instead of leaving it stale
    cache.summary = {"elements": ["junk"]}
    p.get_visible_elements()
    assert p.dropped_elements == 1
    cache.exc = EmptyError()
    assert p.get_visible_elements() == []
    assert p.dropped_elements == 0 and "EmptyError" in p.last_error


def test_perception_field_types_unknown_not_empty():
    cache = Cache(summary={"url": 42, "title": ["x"], "text": {"a": 1},
                           "hints": None})
    p = BrowserPerception(cache)
    assert p.get_current_url() is None and "url" in p.last_error
    assert p.get_page_title() is None and "title" in p.last_error
    assert p.get_page_text() == "" and "text" in p.last_error
    assert p.get_hints() == {} and "hints" in p.last_error

    cache.summary = {"title": "No URL recorded"}
    assert p.get_current_url() is None
    assert p.last_error and "url" in p.last_error

    cache.summary = {"url": "https://x.test/", "title": "",
                     "text": "", "hints": {"has_login": False}}
    assert p.get_current_url() == "https://x.test/"
    assert p.last_error is None
    assert p.get_page_title() is None and p.last_error is None
    assert p.get_page_text() == "" and p.last_error is None
    assert p.get_hints() == {"has_login": False}
    assert p.last_error is None


def test_core_partial_surfaces_and_clears():
    from friday.core import FridayEngine
    engine = FridayEngine()
    cache = Cache(summary={
        "url": "https://x.test/", "title": "X",
        "elements": [{"tag": "button", "text": "Go", "bbox": "abcd"}],
    })
    engine._browser = BrowserPerception(cache)
    state = engine.perceive()
    assert state.browser_connected is True
    assert engine._browser_dropped_elements == 0
    # bbox-only partial (nothing dropped) is still partial, not clean
    assert engine._browser_unknown and "bbox" in engine._browser_unknown

    cache.summary = {"url": "https://x.test/", "title": "X",
                     "elements": []}
    engine.perceive()
    assert engine._browser_unknown is None
    assert engine._browser_dropped_elements == 0


# ------------------------------------------------------------------ callers

def test_adapter_after_url_read_preserves_action_partial():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource

    class Ctrl:
        def __init__(self):
            self._error = None

        @property
        def last_error(self):
            return self._error

        def current_url(self):
            self._error = None  # clean read clears, per controller semantics
            return "https://x.test/"

        def click(self, text):
            self._error = "partial: settle_error: EmptyError"
            return {"ok": True, "settle_error": "EmptyError"}

    ctrl = Ctrl()
    adapter = BrowserAdapter(ctrl)
    el = ResolvedElement(text="Go", source=PerceptionSource.BROWSER,
                         priority=100, confidence=0.9, clickable=True)
    res = asyncio.run(adapter.click(el))
    assert res.is_success is True
    assert ctrl.last_error and "EmptyError" in ctrl.last_error


def test_bridge_success_clears_last_browser_error():
    from friday.bridge import FridayBridge
    bridge = object.__new__(FridayBridge)
    bridge._browser_controller = types.SimpleNamespace(available=True)
    bridge._settings_provider = None
    bridge._settings_snapshot = None
    bridge._last_browser_error = "stale launch failure"
    assert bridge._get_browser_controller() is bridge._browser_controller
    assert not bridge._last_browser_error

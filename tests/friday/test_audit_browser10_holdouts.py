"""Audit browser10 holdouts: blind/pass-only handlers in browser files.

Raising fakes (including empty-message exceptions, whose str() is "")
prove failures are typed and distinguishable from legitimately empty
pages/results, and that consequential actions fail closed instead of
claiming ok. No real browser, window, or network is touched.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import types

import pytest

from friday.actions.browser_controller import BrowserController
from friday.actions.desktop_browser import DesktopBrowserController
from friday.perception.browser import BrowserPerception


class EmptyError(RuntimeError):
    """Exception whose str() is empty (the erasure case)."""

    def __str__(self):
        return ""


def _raiser(exc):
    async def _fn(*a, **k):
        raise exc
    return _fn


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
        return b"png"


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


# ---------------------------------------------------------------- controller

def test_click_empty_exception_is_typed(controller):
    page = FakePage()
    page.get_by_text = lambda *a, **k: (_ for _ in ()).throw(EmptyError())
    # get_by_text raising synchronously inside _click coroutine
    res = controller(page).click("Go")
    assert res["ok"] is False
    assert res["error"] == "EmptyError (empty message)"


def test_read_text_unknown_vs_empty(controller):
    browser_c = controller(FakePage(evaluate_error=EmptyError()))
    assert browser_c.read_text() == ""
    assert "EmptyError" in browser_c.last_error
    browser_c2 = controller(FakePage(evaluate_value=""))
    assert browser_c2.read_text() == ""
    assert browser_c2.last_error is None


def test_get_links_unknown_vs_empty(controller):
    c = controller(FakePage(links_error=EmptyError()))
    assert c.get_links() == []
    assert "EmptyError" in c.last_error
    c2 = controller(FakePage(links_value=[]))
    assert c2.get_links() == []
    assert c2.last_error is None


def test_current_url_unknown(controller):
    c = controller(FakePage(url_error=EmptyError()))
    assert c.current_url() == ""
    assert "EmptyError" in c.last_error


def test_list_tabs_unknown_vs_per_tab_error(controller):
    class BadContext:
        @property
        def pages(self):
            raise EmptyError()
    c = controller(FakePage(), context=BadContext())
    assert c.list_tabs() == []
    assert "EmptyError" in c.last_error

    good = FakePage(url="https://a.test/", title_value="A")
    bad = FakePage(url="https://b.test/", title_error=EmptyError())
    ctx = types.SimpleNamespace(pages=[good, bad])
    tabs = controller(good, context=ctx).list_tabs()
    assert tabs[0]["title"] == "A" and "title_error" not in tabs[0]
    assert tabs[1]["title"] == "" and tabs[1]["title_error"] == "EmptyError (empty message)"


def test_viewport_estimated_flag(controller):
    c = controller(FakePage(evaluate_value={"w": 0, "h": 0, "dpr": 1}))
    vs = c.viewport_size()
    assert vs["width"] == 1280 and vs["ok"] is False
    assert vs["estimated"] is True and vs["error"]
    c2 = controller(FakePage(evaluate_value={"w": 1600, "h": 900, "dpr": 2}))
    vs2 = c2.viewport_size()
    assert (vs2["width"], vs2["height"]) == (1600, 900)
    assert vs2["ok"] is True and vs2["estimated"] is False
    c3 = controller(FakePage(evaluate_error=EmptyError()))
    assert c3.viewport_size()["estimated"] is True
    assert "EmptyError" in c3.last_error


def test_search_both_reads_unknown_is_not_no_results(controller):
    page = FakePage(evaluate_error=EmptyError(), links_error=EmptyError())
    res = controller(page).search_web("q")
    assert res["ok"] is False and "EmptyError" in res["error"]


def test_search_one_read_unknown_is_partial(controller):
    page = FakePage(evaluate_error=EmptyError(),
                    links_value=[{"text": "x", "href": "https://x.test"}])
    res = controller(page).search_web("q")
    assert res["ok"] is True and res["partial"] is True
    assert res["text_error"] == "EmptyError (empty message)" and res["links"]


def test_fill_locator_verified_is_measured(controller):
    els = [{"index": 0, "text": "Name", "tag": "input",
            "selector": "#n", "x": 1, "y": 1}]
    page = FakePage(input_value="something else")
    res = controller(page).fill_index(0, "hello", els)
    assert res["ok"] is True and res["verified"] is False
    assert res["landed"] == "something else"
    page2 = FakePage(input_value_error=EmptyError())
    res2 = controller(page2).fill_index(0, "hello", els)
    assert res2["verified"] is False
    assert res2["verify_error"] == "EmptyError (empty message)"


def test_fill_clear_failure_does_not_type(controller):
    els = [{"index": 0, "text": "", "tag": "input", "selector": "",
            "x": 1, "y": 10}]
    page = FakePage(evaluate_value=0, key_error=EmptyError())
    res = controller(page).fill_index(0, "hello", els)
    assert res["ok"] is False and res["verified"] is False
    assert "EmptyError" in res["error"]
    assert page.typed == []


def test_switch_tab_bring_to_front_failure(controller, tmp_path):
    target = FakePage(url="https://b.test/", bring_error=EmptyError())
    ctx = types.SimpleNamespace(pages=[FakePage(), target])
    res = controller(FakePage(), context=ctx).switch_tab(1)
    assert res["ok"] is False and res["switched"] is True
    assert res["brought_to_front"] is False
    assert "EmptyError" in res["error"]


def test_upload_count_unknown_fails_closed(controller, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    page = FakePage(count_error=EmptyError())
    res = controller(page).upload_file(str(f))
    assert res["ok"] is False and "EmptyError" in res["error"]
    assert page.uploaded is None


def test_click_settle_failure_still_clicked(controller):
    page = FakePage(wait_error=EmptyError())
    res = controller(page).click("Go")
    assert res["ok"] is True and res["settle_error"] == "EmptyError (empty message)"
    assert page.clicked is True


def test_navigate_title_unknown_but_landed(controller, monkeypatch):
    monkeypatch.setattr(
        "friday.safety.web_fetch.resolved_private_refusal",
        lambda url, resolver=None: None)
    page = FakePage(title_error=EmptyError(), evaluate_value=5)
    res = controller(page).navigate("https://example.test/x")
    assert res["ok"] is True and res["title_error"] == "EmptyError (empty message)"
    page2 = FakePage(goto_error=EmptyError())
    res2 = controller(page2).navigate("https://example.test/x")
    assert res2["ok"] is False and res2["error"] == "EmptyError (empty message)"


def test_observe_and_press_settled_flags(controller):
    page = FakePage(load_state_error=EmptyError(), evaluate_value=[])
    c = controller(page)
    obs = c.observe_interactive()
    assert obs["ok"] is True and obs["settled"] is False
    res = c.press("Enter")
    assert res["ok"] is True and res["settled"] is False


def test_dialog_unhandled_recorded(controller):
    page = FakePage()
    c = controller(page)
    assert c._attach_dialog_handler(page) is True

    class Dialog:
        type = "confirm"
        message = "sure?"

        async def accept(self):
            raise EmptyError()

        async def dismiss(self):
            raise EmptyError()

    asyncio.run(page.dialog_handler(Dialog()))
    assert c.last_dialog()["handled"] is False
    assert c.last_dialog()["accept_error"] == "EmptyError (empty message)"
    assert "EmptyError" in c.last_error


def test_dialog_attach_failure_recorded(controller):
    page = FakePage(on_error=EmptyError())
    c = controller(page)
    assert c._attach_dialog_handler(page) is False
    assert "EmptyError" in c.last_error


def test_screenshot_unknown(controller):
    c = controller(FakePage(screenshot_error=EmptyError()))
    assert c.screenshot_image() is None
    assert "EmptyError" in c.last_error


def test_stop_cleanup_failure_clears_refs(controller):
    c = controller(FakePage())

    class Playwright:
        async def stop(self):
            raise EmptyError()
    c._playwright = Playwright()
    thread = c._thread
    res = c.stop()
    assert res["ok"] is False and "EmptyError" in res["error"]
    assert c._loop is None and c._thread is None and c._page is None
    assert c._playwright is None and not thread.is_alive()
    assert c.stop() == {"ok": True, "error": None}


def test_start_connect_failure_cleans_loop(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    c = BrowserController()

    async def boom():
        raise EmptyError()
    c._connect = boom
    assert c.start() is False
    assert "EmptyError" in c.last_error
    assert c._loop is None and c._thread is None


# ---------------------------------------------------------------- browser.py

class _Auto:
    def __init__(self, result=None, exc=None):
        self.result = result
        self.exc = exc

    def _ret(self):
        if self.exc:
            raise self.exc
        return self.result

    def navigate_to(self, url):
        return self._ret()

    def click_text(self, text):
        return self._ret()

    def type_text(self, text):
        return self._ret()


# ---------------------------------------------------------------- desktop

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


class RefusingWindow:
    isMinimized = False
    left, top, width, height = 0, 0, 800, 600

    def activate(self):
        raise EmptyError()

    def restore(self):
        pass


def test_desktop_foreground_refusal_blocks_input(fake_pyautogui):
    c = DesktopBrowserController()
    c._started = True
    c._window = RefusingWindow()
    for res in (c.navigate("https://x.test"), c.type_text("hi"),
                c.press("enter"), c.search_web("q")):
        assert res["ok"] is False and "EmptyError" in res["error"]
    assert fake_pyautogui["typewrite"] == []
    assert fake_pyautogui["hotkey"] == []
    assert fake_pyautogui["press"] == []


def test_desktop_viewport_estimated(fake_pyautogui, monkeypatch):
    mod = sys.modules["pyautogui"]
    mod.getActiveWindow = lambda: types.SimpleNamespace(width=0, height=0)
    vs = DesktopBrowserController().viewport_size()
    assert vs["ok"] is False and vs["estimated"] is True and vs["width"] == 1280
    mod.getActiveWindow = lambda: (_ for _ in ()).throw(EmptyError())
    c = DesktopBrowserController()
    assert c.viewport_size()["estimated"] is True
    assert "EmptyError" in c.last_error


def test_desktop_read_unknown_and_screenshot(fake_pyautogui, monkeypatch):
    import friday.perception.active_window as aw

    def boom(**k):
        raise EmptyError()
    monkeypatch.setattr(aw, "observe_active_window", boom)
    browser_c = DesktopBrowserController()
    assert browser_c.read_text() == ""
    assert browser_c._read_unknown is True and "EmptyError" in browser_c.last_error
    obs = browser_c.observe_interactive()
    assert obs["ok"] is False and "EmptyError" in obs["error"]

    browser_c._screen = types.SimpleNamespace(
        grab=lambda: (_ for _ in ()).throw(EmptyError()))
    assert browser_c.screenshot_image() is None
    assert "EmptyError" in browser_c.last_error
    assert browser_c.get_links() == [] and browser_c.links_supported is False


def test_desktop_fill_landed_is_observed_excerpt(fake_pyautogui):
    c = DesktopBrowserController()
    c.read_text = lambda n=4000: "prefix query suffix"
    c._read_unknown = False
    els = [{"index": 0, "text": "Search", "x": 10, "y": 10}]
    res = c.fill_index(0, "query", els)
    assert res["verified"] is True
    assert "prefix" in res["landed"] and res["landed"] != "query"


def test_desktop_empty_exception_typed(fake_pyautogui):
    mod = sys.modules["pyautogui"]
    mod.typewrite = lambda *a, **k: (_ for _ in ()).throw(EmptyError())
    c = DesktopBrowserController()
    c._started = True
    res = c.type_text("hi")
    assert res["ok"] is False and res["error"] == "EmptyError (empty message)"


# ---------------------------------------------------------------- perception

class Cache:
    def __init__(self, summary=None, exc=None):
        self.summary = summary
        self.exc = exc

    def get_browser_summary(self):
        if self.exc:
            raise self.exc
        return self.summary


def test_perception_unknown_vs_empty():
    p = BrowserPerception(Cache(exc=EmptyError()))
    assert p.available is False and p.summary_known is False
    assert "EmptyError" in p.last_error
    assert p.get_hints() == {} and p.summary_known is False
    assert p.get_page_text() == "" and p.get_visible_elements() == []

    p2 = BrowserPerception(Cache(summary={}))
    assert p2.get_hints() == {} and p2.summary_known is True
    assert p2.get_current_url() is None and p2.summary_known is True


def test_perception_bad_bbox_keeps_element_and_drops_counted():
    summary = {"elements": [
        {"tag": "button", "text": "Go", "bbox": "abcd"},
        "not-a-dict",
        {"tag": "a", "text": "Link", "bbox": [1, 2, 3, 4]},
    ], "links": "not-a-list"}
    p = BrowserPerception(Cache(summary=summary))
    els = p.get_visible_elements()
    texts = [e.text for e in els]
    assert texts == ["Go", "Link"]
    assert els[0].bbox is None and els[1].bbox is not None
    assert p.dropped_elements == 1
    assert p.last_error  # non-list links / bad bbox recorded

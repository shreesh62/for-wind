"""Overnight browser29 holdouts: tab identity / dialog / unknown-UI chaos.

VM-only fakes; no real browser, network, PC, or sends.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from friday.actions.browser_controller import BrowserController
from friday.human.dialogs import DialogSnapshot, classify_dialog


def _dlg(title, body, buttons, goal="open the page", purpose=""):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body], buttons=buttons),
        goal=goal, purpose=purpose)


# --------------------------------------------------------------- dialogs
@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Use camera?", "example.com", ["Allow", "Cancel"],
     "join the meeting with camera"),
    ("Use microphone?", "example.com", ["Allow", "Don't allow"],
     "join the meeting"),
    ("Read clipboard?", "example.com", ["Allow", "Cancel"], "paste it"),
    ("Use location?", "example.com", ["Allow", "Cancel"],
     "find nearby places"),
    ("Show notifications?", "example.com", ["Allow", "Cancel"],
     "read the news"),
    ("Get notified", "Turn on notifications for updates",
     ["Allow", "No thanks"], "turn on notifications"),
    ("example.com wants to connect to a serial port", "",
     ["Allow", "Cancel"], "connect the device"),
    ("example.com wants to connect to a USB device", "",
     ["Allow", "Cancel"], "connect the device"),
])
def test_permission_allow_cancel_shape_is_human(title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.kind == "permission" and d.action == "human", d
    assert d.button == ""


def test_save_password_never_auto_accepted_or_nevered():
    for goal in ("sign in to example", "play music", "save my password"):
        d = _dlg("Save password?", "Save your password for example.com",
                 ["Save", "Never", "No thanks"], goal)
        assert d.button not in ("save", "never"), (goal, d)
    # Explicit save goal is the user's decision, not a blind decline.
    d = _dlg("Save password?", "Save your password for example.com",
             ["Save", "No thanks"], "save my password")
    assert d.action == "human", d


def test_autofill_save_explicit_goal_not_declined():
    d = _dlg("Save address?", "Save this address for autofill?",
             ["Save", "No thanks"], "save my address for autofill")
    assert d.action == "human" and d.button == "", d
    # Unrelated goal: declining keeps the task moving, never Save.
    d = _dlg("Save address?", "Save this address for autofill?",
             ["Save", "No thanks"], "read the article")
    assert d.action == "click" and d.button == "no thanks", d


@pytest.mark.parametrize("buttons", [["Keep", "Discard"],
                                     ["Keep", "Discard", "Close"],
                                     ["Keep anyway", "Discard"]])
def test_dangerous_download_keep_is_human(buttons):
    d = _dlg("Dangerous file blocked",
             "This file may harm your computer", buttons,
             "download the file")
    assert d.action == "human" and d.button == "", d
    assert d.kind == "download_danger", d


def test_beforeunload_reload_variant():
    d = _dlg("Reload site?", "Changes you made may not be saved.",
             ["Reload", "Cancel"], "reload the page")
    assert d.kind == "leave_site" and d.action == "human", d
    d = _dlg("Leave site?", "Changes you made may not be saved.",
             ["Leave", "Stay"], "close the tab", purpose="close_tab")
    assert d.action == "human", d


def test_cookie_and_cert_stay_human():
    d = _dlg("We value your privacy", "We use cookies to improve",
             ["Accept all", "Manage preferences"], "read the article")
    assert d.kind == "cookie_consent" and d.action == "human", d
    d = _dlg("Your connection is not private",
             "Attackers might steal your information",
             ["Advanced", "Back to safety"], "open the bank site")
    assert d.action == "human" and d.button == "", d


# ---------------------------------------------------------- fake browser
class _Loc:
    def __init__(self, page, count=1):
        self._page = page
        self._count = count
        self.first = self

    async def count(self):
        return self._count

    async def click(self, **k):
        self._page.clicked.append(True)

    async def scroll_into_view_if_needed(self, **k):
        pass


class _Keyboard:
    def __init__(self, page):
        self._page = page

    async def press(self, key):
        self._page.keys.append(key)

    async def type(self, text, **k):
        self._page.typed.append(text)


class _Mouse:
    def __init__(self, page):
        self._page = page

    async def click(self, x, y):
        self._page.mouse_clicks.append((x, y))


class FakePage:
    def __init__(self, url="https://example.com/", closed=False,
                 title="Example"):
        self.url = url
        self._closed = closed
        self._title = title
        self.handlers = {}
        self.clicked = []
        self.keys = []
        self.typed = []
        self.mouse_clicks = []
        self.goto_calls = []
        self.keyboard = _Keyboard(self)
        self.mouse = _Mouse(self)
        self.viewport_size = None
        self.frames = []
        self._opener = None
        self.evaluate_value = 5

    def is_closed(self):
        return self._closed

    def on(self, event, fn):
        self.handlers[event] = fn

    async def opener(self):
        return self._opener

    async def title(self):
        if self._closed:
            raise RuntimeError("Target page closed")
        return self._title

    async def goto(self, url, **k):
        if self._closed:
            raise RuntimeError(
                "Target page, context or browser has been closed")
        self.goto_calls.append(url)
        self.url = url

    async def evaluate(self, js, *a):
        if self._closed:
            raise RuntimeError("Target page closed")
        return self.evaluate_value

    async def wait_for_timeout(self, ms):
        pass

    async def wait_for_load_state(self, *a, **k):
        if self._closed:
            raise RuntimeError("Target page closed")

    async def bring_to_front(self):
        if self._closed:
            raise RuntimeError("Target page closed")

    def get_by_text(self, text, exact=False):
        return _Loc(self)

    def get_by_role(self, role, name=None, exact=False):
        return _Loc(self)

    def locator(self, selector):
        return _Loc(self)


class FakeContext:
    def __init__(self, pages):
        self.pages = list(pages)
        self.new_calls = 0
        self.handlers = {}

    async def new_page(self):
        self.new_calls += 1
        page = FakePage("about:blank", title="")
        self.pages.append(page)
        return page

    def on(self, event, fn):
        self.handlers[event] = fn


@pytest.fixture
def make():
    made = []

    def factory(page, context=None):
        c = BrowserController()
        c._thread = threading.Thread(target=c._run_loop, daemon=True)
        c._thread.start()
        for _ in range(200):
            if c._loop is not None:
                break
            threading.Event().wait(0.01)
        c._started = True
        c._page = page
        c._context = context
        c._own_tab = True
        c._resolver = lambda host: ["93.184.216.34"]
        made.append(c)
        return c

    yield factory
    for c in made:
        c.stop()


# ------------------------------------------------------------ tab identity
def test_own_tab_closed_navigate_reopens_fresh_own_tab(make):
    dead = FakePage(closed=True)
    user = FakePage("https://user.example/", title="User tab")
    ctx = FakeContext([dead, user])
    c = make(dead, ctx)
    assert c.available is False  # closed tab is not available
    out = c.navigate("https://example.com/next")
    assert out["ok"] is True, out
    assert ctx.new_calls == 1
    assert c._page is not dead and c._page is not user
    assert user.goto_calls == []  # user's tab never hijacked
    assert out.get("tab_reopened") is True


def test_own_tab_closed_read_fails_honestly_not_blank(make):
    dead = FakePage(closed=True)
    ctx = FakeContext([dead])
    c = make(dead, ctx)
    out = c.observe_interactive()
    assert out["ok"] is False and "closed" in out["error"], out
    assert ctx.new_calls == 0  # reading a fresh blank would fake empty


def test_switch_to_closed_tab_refused_page_unchanged(make):
    mine = FakePage("https://a.example/")
    dead = FakePage("https://a.example/", closed=True)
    ctx = FakeContext([mine, dead])
    c = make(mine, ctx)
    tabs = c.list_tabs()
    assert tabs[1]["closed"] is True and tabs[0]["closed"] is False
    out = c.switch_tab(1)
    assert out["ok"] is False and c._page is mine, out


def test_duplicate_title_tabs_distinguished_by_url_and_active(make):
    a = FakePage("https://a.example/one", title="Same")
    b = FakePage("https://a.example/two", title="Same")
    ctx = FakeContext([a, b])
    c = make(a, ctx)
    tabs = c.list_tabs()
    assert [t["url"] for t in tabs] == [
        "https://a.example/one", "https://a.example/two"]
    assert tabs[0]["active"] is True and tabs[1]["active"] is False


def test_popup_adoption_reverifies_current_page():
    async def scenario():
        c = BrowserController()
        mine = FakePage("https://a.example/")
        other = FakePage("https://b.example/")
        c._page = mine
        c._context = FakeContext([mine, other])
        popup = FakePage("https://popup.example/")
        popup._opener = mine
        # A switch lands before the adoption check runs: the popup
        # must not override the newer explicit working tab.
        c._on_new_page(popup)
        c._page = other
        await asyncio.sleep(0.05)
        assert c._page is other
        # Internal popup never adopted even from our page.
        c._page = mine
        internal = FakePage("chrome://settings")
        internal._opener = mine
        c._on_new_page(internal)
        await asyncio.sleep(0.05)
        assert c._page is mine
    asyncio.run(scenario())


def test_user_navigated_own_tab_mutations_refused_stale(make):
    page = FakePage("https://example.com/inbox")
    ctx = FakeContext([page])
    c = make(page, ctx)
    page.evaluate_value = {"elements": [], "partial_reasons": []}
    out = c.observe_interactive()
    assert out["ok"] is True, out
    page.url = "https://bank.example/transfer"  # user took the tab
    res = c.click("Send")
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.clicked == []
    res = c.click_xy(10, 10)
    assert res["ok"] is False and page.mouse_clicks == [], res
    res = c.press("Enter")
    assert res["ok"] is False and page.keys == [], res
    # Re-observing the new page rebinds identity; actions work again.
    c.observe_interactive()
    res = c.click("Send")
    assert res["ok"] is True, res


def test_pdf_viewer_tab_reported_partial(make):
    page = FakePage("https://example.com/report.pdf")
    ctx = FakeContext([page])
    c = make(page, ctx)
    page.evaluate_value = {"elements": [], "partial_reasons": []}
    out = c.observe_interactive()
    assert out.get("pdf_viewer") is True, out
    assert out.get("partial") is True, out


def test_iframe_element_located_via_its_frame(make):
    page = FakePage("https://example.com/")
    frame_page = FakePage("https://embed.example/widget")
    page.frames = [frame_page]
    ctx = FakeContext([page])
    c = make(page, ctx)
    page.evaluate_value = {"elements": [{
        "index": 0, "role": "button", "tag": "button", "text": "Play",
        "editable": False, "selector": "#play", "type": "", "name": "",
        "truncated_label": False, "disabled": False, "visible": True,
        "in_view": True, "x": 50, "y": 50,
        "frame_url": "https://embed.example/widget"}],
        "partial_reasons": []}
    out = c.observe_interactive()
    assert out["elements"][0].get("frame_url") == \
        "https://embed.example/widget", out
    res = c.click_index(0, out["elements"])
    assert res["ok"] is True, res
    assert frame_page.clicked == [True] and page.clicked == []


def test_observe_js_reports_loading_canvas_shadow_virtual():
    # The JS itself cannot run without a browser; pin that the
    # snapshot script carries the partial-inventory detectors so a
    # canvas/skeleton/shadow/virtualised page is not clean-empty.
    import inspect
    from friday.human.perception import DOM_SNAPSHOT_JS
    for marker in ("aria-busy", "canvas", "shadowRoot", "iframe",
                   "readyState", "partial_reasons"):
        assert marker in DOM_SNAPSHOT_JS, marker
    src = inspect.getsource(BrowserController.observe_interactive)
    for marker in ("aria-busy", "canvas", "readyState",
                   "aria-setsize", "elementFromPoint"):
        assert marker in src, marker


def test_dom_partial_reasons_mark_truncated():
    from friday.human.perception import observation_from_dom
    obs = observation_from_dom({
        "title": "App", "url": "https://x.example/", "elements": [],
        "text": "", "truncated": False, "total_seen": 0,
        "partial_reasons": ["canvas-only content not in DOM"]})
    assert obs.truncated is True
    assert "canvas" in str(obs.geometry.get("partial_reasons"))


def test_candidates_carry_bounds_to_distinguish_duplicates():
    from friday.human.perception import Element, Observation
    obs = Observation(surface="browser", url="https://x.example/",
                      elements=(
                          Element(ref="e0", role="button", name="Play",
                                  bounds=(10, 10, 80, 30)),
                          Element(ref="e1", role="button", name="Play",
                                  bounds=(10, 200, 80, 30))))
    cands = obs.candidates("Play")
    assert len(cands) == 2
    assert cands[0]["bounds"] != cands[1]["bounds"], cands


# ------------------------------------------------------- surfaces lane
class _SyncPage:
    def __init__(self, url="https://example.com/", closed=False):
        self.url = url
        self._closed = closed
        self.goto_calls = []
        self.handlers = {}

    def is_closed(self):
        return self._closed

    def on(self, event, fn):
        self.handlers[event] = fn

    def goto(self, target, wait_until=None):
        if self._closed:
            raise RuntimeError("Target page closed")
        self.goto_calls.append(target)
        self.url = target

    def evaluate(self, js):
        if self._closed:
            raise RuntimeError("Target page closed")
        return {"title": "T", "url": self.url, "elements": [],
                "text": "", "truncated": False, "total_seen": 0}


class _SyncContext:
    def __init__(self, pages):
        self.pages = list(pages)
        self.new_calls = 0
        self.handlers = {}

    def new_page(self):
        self.new_calls += 1
        page = _SyncPage("about:blank")
        self.pages.append(page)
        return page

    def on(self, event, fn):
        self.handlers[event] = fn


def test_surface_own_tab_closed_open_reopens_not_hijack():
    from friday.human.surfaces import BrowserSurface
    dead = _SyncPage(closed=True)
    user = _SyncPage("https://user.example/")
    ctx = _SyncContext([dead, user])
    surface = BrowserSurface(dead)
    surface._context = ctx
    surface._own_tab = True
    surface._resolver = lambda host: ["93.184.216.34"]
    out = surface.open("https://example.com/next")
    assert "navigated" in out
    assert ctx.new_calls == 1 and user.goto_calls == []
    assert surface._page is not dead and surface._page is not user


def test_surface_closed_observe_honest_error():
    from friday.human.surfaces import BrowserSurface, SurfaceUnavailable
    surface = BrowserSurface(_SyncPage(closed=True))
    surface._context = _SyncContext([])
    surface._own_tab = True
    with pytest.raises(SurfaceUnavailable, match="closed"):
        surface.observe()


def test_surface_connect_cdp_multiple_contexts_refused():
    from friday.human.surfaces import BrowserSurface, SurfaceUnavailable

    class Browser:
        contexts = [_SyncContext([]), _SyncContext([])]

    class Chromium:
        def connect_over_cdp(self, endpoint):
            return Browser()

    class PW:
        chromium = Chromium()

    with pytest.raises(SurfaceUnavailable, match="multiple"):
        BrowserSurface.connect_cdp(
            "http://127.0.0.1:9222",
            verify_fn=lambda e: {"is_real_chrome": True},
            playwright_factory=lambda: PW())


def test_needs_choice_wording_honest_not_resumable():
    # Candidates identical + snapshot refs stale by design:
    # a chat reply cannot safely resume, wording must say so
    # instead of implying "which one?" is answerable here.
    import inspect
    from friday.human import executor as ex
    src = inspect.getsource(ex)
    assert "cannot resume" in src
    assert "distinguishing detail" in src

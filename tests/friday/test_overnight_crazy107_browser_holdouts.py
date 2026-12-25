"""crazy107 browser round3 holdouts: unseen adversarial shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
General rules probed: every mutating op shares the stale-tab
fence (index ops included, unbound legacy elements too); a
navigation the agent itself caused rebinds tab identity so the
next op is not false-stale; coordinate clicks stay inside the
measured viewport; a redirect into a login/CAPTCHA/paywall/
age/region wall, an https downgrade, or an internal page is
named partial/human, never a clean landing; a secret query
never leaves in a search URL; popup/switch adoption binds the
fence immediately; tab state the CDP page cannot prove
(pinned/muted/audible) is unknown, not false; screen-share /
install-app / certificate dialogs follow the browser-chrome
commit rule (explicit goal = human, unrelated = step back,
certificate never bypassed); a picker commit verb in the goal
is not a device identity; site-scoped and Windows-scoped
search stay in their lanes, never Googled with scope words.
"""
from __future__ import annotations

import asyncio
import re
import threading

import pytest

from friday.actions.browser_controller import BrowserController
from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog


class _Loc:
    def __init__(self, page, count=1):
        self._page = page
        self._count = count
        self.first = self

    async def count(self):
        return self._count

    async def click(self, **k):
        self._page.clicked.append(True)
        if self._page.click_nav:
            self._page.url = self._page.click_nav

    async def scroll_into_view_if_needed(self, **k):
        pass

    async def fill(self, value, **k):
        self._page.filled.append(value)

    async def input_value(self, **k):
        return self._page.filled[-1] if self._page.filled else ""

    async def set_input_files(self, files, **k):
        self._page.uploaded = list(files)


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
        if self._page.click_nav:
            self._page.url = self._page.click_nav


class FakePage:
    def __init__(self, url="https://example.com/", title="Example",
                 closed=False, goto_url=None):
        self.url = url
        self._title = title
        self._closed = closed
        self.goto_url = goto_url
        self.handlers = {}
        self.clicked = []
        self.keys = []
        self.typed = []
        self.mouse_clicks = []
        self.goto_calls = []
        self.filled = []
        self.uploaded = None
        self.keyboard = _Keyboard(self)
        self.mouse = _Mouse(self)
        self.viewport_size = {"width": 1280, "height": 800}
        self.frames = []
        self._opener = None
        self.click_nav = None
        self.loc_count = 1
        self.scroll_y = 0
        self.observe_value = {"elements": [],
                              "partial_reasons": []}
        self.text_value = {"text": "hello world", "total": 11}
        self.search_text = "result one result two"
        self.links_value = {"links": [], "total": 0}
        self.download = None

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
            raise RuntimeError("Target page closed")
        self.goto_calls.append(url)
        self.url = self.goto_url or url

    async def evaluate(self, js, *a):
        js = str(js)
        if self._closed:
            raise RuntimeError("Target page closed")
        if "location.href" in js:
            return [self.url, "complete", self._title,
                    100, 10, 0, self.scroll_y]
        if "activeElement" in js and "a.value" in js:
            return self.filled[-1] if self.filled else ""
        if "activeElement" in js:
            return ["INPUT", "f@0,0,10,10", "text", "", "", ""]
        if "scrollX" in js:
            return [0, self.scroll_y]
        if "partial_reasons" in js or "const out" in js:
            return self.observe_value
        if "innerText" in js and "5000" in js:
            return self.search_text
        if "document.body.innerText" in js or "(cap)" in js:
            return self.text_value
        if "innerWidth" in js:
            return {"w": 1280, "h": 800, "dpr": 2.0}
        if "scrollTo" in js or "scrollBy" in js:
            m = re.search(r"scroll(?:To\(0,|By\(0,)\s*(-?\d+)",
                          js)
            if m:
                self.scroll_y = int(m.group(1))
            return None
        if js.strip() == "window.scrollY":
            return self.scroll_y
        return 5

    async def eval_on_selector_all(self, sel, js):
        return self.links_value

    async def wait_for_timeout(self, ms):
        pass

    async def wait_for_load_state(self, *a, **k):
        if self._closed:
            raise RuntimeError("Target page closed")

    async def bring_to_front(self):
        if self._closed:
            raise RuntimeError("Target page closed")

    def get_by_text(self, text, exact=False):
        return _Loc(self, self.loc_count)

    def get_by_role(self, role, name=None, exact=False):
        return _Loc(self, self.loc_count)

    def locator(self, selector):
        return _Loc(self, self.loc_count)

    def expect_download(self, timeout=None):
        page = self

        class Ctx:
            async def __aenter__(self):
                async def _value():
                    return page.download
                import types
                return types.SimpleNamespace(value=_value())

            async def __aexit__(self, *a):
                return False
        return Ctx()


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
        c._thread = threading.Thread(
            target=c._run_loop, daemon=True)
        c._thread.start()
        for _ in range(200):
            if c._loop is not None:
                break
            threading.Event().wait(0.01)
        c._started = True
        c._page = page
        c._context = context or FakeContext([page])
        c._own_tab = True
        c._resolver = lambda host: ["93.184.216.34"]
        made.append(c)
        return c

    yield factory
    for c in made:
        c.stop()


def _el(**kw):
    base = {"index": 0, "text": "Send", "tag": "button",
            "role": "button", "editable": False,
            "selector": "#send", "x": 100, "y": 100,
            "visible": True, "disabled": False,
            "in_view": True, "occluded": False,
            "frame_url": ""}
    base.update(kw)
    return base


# ------------------------------------------- fence: index ops
def test_click_index_unbound_stale_tab_refused(make):
    page = FakePage("https://example.com/inbox")
    c = make(page)
    c._note_expected(page.url)
    page.url = "https://bank.example/transfer"
    res = c.click_index(0, [_el()])
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.clicked == [] and page.mouse_clicks == []


def test_fill_index_unbound_stale_tab_refused(make):
    page = FakePage("https://example.com/form")
    c = make(page)
    c._note_expected(page.url)
    page.url = "https://bank.example/transfer"
    res = c.fill_index(0, "500", [_el(editable=True,
                                      text="Amount")])
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.filled == [] and page.typed == []


def test_click_index_own_navigation_rebinds_fence(make):
    page = FakePage("https://example.com/inbox")
    page.click_nav = "https://example.com/sent"
    c = make(page)
    c._note_expected(page.url)
    res = c.click_index(0, [_el()])
    assert res["ok"] is True and res["changed"] is True, res
    # The navigation was ours: the next op is not false-stale.
    res = c.press("Enter")
    assert res["ok"] is True, res
    assert page.keys == ["Enter"]


def test_click_xy_own_navigation_rebinds_fence(make):
    page = FakePage("https://example.com/a")
    page.click_nav = "https://example.com/b"
    c = make(page)
    c._note_expected(page.url)
    res = c.click_xy(100, 100)
    assert res["ok"] is True, res
    res = c.click("Next")
    assert res["ok"] is True, res


def test_spa_route_change_by_user_is_stale(make):
    page = FakePage("https://app.example/dashboard")
    c = make(page)
    c._note_expected(page.url)
    page.url = "https://app.example/settings/billing"
    res = c.click_index(0, [_el(text="Delete")])
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.clicked == []


# ------------------------------------- coordinate viewport bound
@pytest.mark.parametrize("x,y", [(1280, 100), (100, 800),
                                 (99999, 99999), (2000, 10)])
def test_click_xy_outside_viewport_refused(make, x, y):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.click_xy(x, y)
    assert res["ok"] is False, res
    assert page.mouse_clicks == []


def test_click_xy_inside_viewport_clicks(make):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.click_xy(1279, 799)
    assert res["ok"] is True, res
    assert page.mouse_clicks == [(1279, 799)]


def test_click_index_coords_fallback_outside_viewport(make):
    page = FakePage("https://example.com/")
    page.loc_count = 0
    c = make(page)
    c._note_expected(page.url)
    # Locator cleanly absent is stale; use a selector-less,
    # text-less row so the coords fallback is reached with an
    # x beyond the measured viewport (zoom/DPI mismatch).
    res = c.click_index(0, [_el(text="", selector="",
                                x=5000, y=100)])
    assert res["ok"] is False, res
    assert page.mouse_clicks == []


def test_fill_coords_fallback_occluded_refused(make):
    page = FakePage("https://example.com/form")
    page.loc_count = 0
    c = make(page)
    c._note_expected(page.url)
    res = c.fill_index(0, "hi", [_el(
        text="", selector="", editable=True, occluded=True)])
    assert res["ok"] is False, res
    assert page.mouse_clicks == [] and page.typed == []


def test_download_coords_fallback_occluded_refused(
        make, tmp_path):
    page = FakePage("https://example.com/files")
    page.loc_count = 0
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(
        text="", selector="", occluded=True)],
        dest_dir=str(tmp_path))
    assert res["ok"] is False, res
    assert page.mouse_clicks == []


# ------------------------------------------ navigation walls
@pytest.mark.parametrize("landed,title,wall", [
    ("https://example.com/login?next=/account",
     "Sign in", "login"),
    ("https://example.com/signin", "Sign in", "login"),
    ("https://example.com/captcha",
     "Verify you are human", "captcha"),
    ("https://example.com/challenge",
     "Security check required", "captcha"),
    ("https://example.com/paywall",
     "Subscribe to continue reading", "paywall"),
    ("https://example.com/age-check",
     "Are you 18 or older?", "age"),
    ("https://example.com/region",
     "Not available in your country", "region"),
])
def test_navigate_redirect_into_wall_partial_human(
        make, landed, title, wall):
    page = FakePage(goto_url=landed, title=title)
    c = make(page)
    out = c.navigate("https://example.com/account")
    assert out["ok"] is True, out
    assert out["url"] == landed, out
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out
    assert wall in str(out.get("wall", "")).lower() or \
        wall in str(out.get("perception_error", "")).lower(), out


def test_navigate_explicit_login_landing_flagged_not_partial(
        make):
    page = FakePage(goto_url="https://example.com/login",
                    title="Sign in")
    c = make(page)
    out = c.navigate("https://example.com/login")
    assert out["ok"] is True and out["redirected"] is False, out
    assert not out.get("partial"), out
    assert "login" in str(out.get("wall", "")).lower(), out


def test_navigate_article_about_captcha_not_wall(make):
    page = FakePage(
        goto_url="https://example.com/captcha-history",
        title="The history of the captcha")
    c = make(page)
    out = c.navigate("https://example.com/captcha-history")
    assert out["ok"] is True, out
    assert not out.get("partial"), out
    assert not out.get("human_required"), out


def test_navigate_https_downgrade_named(make):
    page = FakePage(goto_url="http://example.com/account")
    c = make(page)
    out = c.navigate("https://example.com/account")
    assert out.get("partial") is True, out
    assert "downgrade" in str(
        out.get("perception_error", "")).lower(), out


def test_navigate_redirect_to_internal_partial_human(make):
    page = FakePage(goto_url="chrome://settings",
                    title="Settings")
    c = make(page)
    out = c.navigate("https://example.com/x")
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out
    assert "internal" in str(
        out.get("perception_error", "")).lower(), out


def test_navigate_token_query_not_echoed(make):
    page = FakePage()
    c = make(page)
    out = c.navigate(
        "https://example.com/reset?token=abc123secret&id=7")
    assert out["ok"] is True, out
    assert "abc123secret" not in str(out), out
    assert "id=7" in out["url"], out


def test_observe_wall_page_partial_human(make):
    page = FakePage("https://example.com/article",
                    title="Subscribe to continue reading")
    page.observe_value = {"elements": [_el(text="Subscribe")],
                          "partial_reasons": []}
    c = make(page)
    out = c.observe_interactive()
    assert out["ok"] is True, out
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out
    assert any("paywall" in r or "wall" in r
               for r in out.get("partial_reasons", [])), out


def test_observe_captcha_url_partial_human(make):
    page = FakePage("https://example.com/captcha",
                    title="Verify you are human")
    c = make(page)
    out = c.observe_interactive()
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out


# ------------------------------------------------- search lanes
@pytest.mark.parametrize("query", [
    "my password is hunter2secret",
    "search my otp is 482916",
    "api key sk-live-1234567890abcdef",
])
def test_search_web_secret_query_never_sent(make, query):
    page = FakePage()
    c = make(page)
    out = c.search_web(query)
    assert out["ok"] is False, out
    assert page.goto_calls == []
    assert "hunter2secret" not in str(out)
    assert "482916" not in str(out)


def test_search_web_captcha_wall_partial_human(make):
    page = FakePage()
    page.search_text = (
        "Our systems have detected unusual traffic from "
        "your computer network. Complete the captcha.")
    page.links_value = []
    c = make(page)
    out = c.search_web("weather tomorrow")
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out
    assert out.get("captcha") is True, out


def test_search_web_clean_results_not_wall(make):
    page = FakePage()
    page.search_text = "Tomorrow will be sunny, 28 degrees."
    page.links_value = [{"text": "Weather forecast",
                         "href": "https://weather.example/"}]
    c = make(page)
    out = c.search_web("weather tomorrow")
    assert out["ok"] is True, out
    assert not out.get("human_required"), out
    assert not out.get("captcha"), out


def _plan(text):
    p = GoalPlanner().heuristic_plan(text)
    return p.steps if p and p.steps else []


def _no_google(text):
    steps = _plan(text)
    blob = " ".join(str(s.target) + " " + str(s.text)
                    for s in steps)
    assert "google.com/search" not in blob, (text, steps)
    return steps


@pytest.mark.parametrize("text,query", [
    ("search windows for shoes", "shoes"),
    ("search in windows for notepad", "notepad"),
])
def test_search_windows_lane_never_google(text, query):
    steps = _no_google(text)
    assert steps, text
    assert any(s.action == "type" and s.text == query
               for s in steps), steps
    assert not any(s.action == "key" and
                   str(s.target).lower() == "enter"
                   for s in steps), steps


@pytest.mark.parametrize("text", [
    "search this site for shoes",
    "search shoes on this website",
    "search this website for refund policy",
    "search in this site for invoice",
])
def test_search_this_site_never_googled(text):
    steps = _no_google(text)
    # Site search box identity is unproven for this grammar:
    # honest no-plan, never a web search with scope words.
    assert steps == [], (text, steps)


def test_search_windows_topic_still_web_search():
    steps = _plan("search windows 11 release date")
    blob = " ".join(str(s.target) for s in steps)
    assert "google.com/search" in blob, steps
    assert "release" in blob, steps


# --------------------------------------------- tab identity
def test_switch_to_own_tab_keeps_own_identity(make):
    mine = FakePage("https://a.example/")
    other = FakePage("https://b.example/")
    c = make(mine, FakeContext([mine, other]))
    out = c.switch_tab(0)
    assert out["ok"] is True, out
    assert c._own_tab is True, out
    assert c._adopted_existing_tab is not True, out
    assert out.get("own_tab") is True, out


def test_switch_to_user_tab_marks_adopted(make):
    mine = FakePage("https://a.example/")
    user = FakePage("https://user.example/")
    c = make(mine, FakeContext([mine, user]))
    out = c.switch_tab(1)
    assert out["ok"] is True, out
    assert c._own_tab is False and out.get("own_tab") is False


def test_list_tabs_unknown_state_honest(make):
    mine = FakePage("https://a.example/")
    user = FakePage("https://user.example/")
    c = make(mine, FakeContext([mine, user]))
    tabs = c.list_tabs()
    assert tabs[0].get("own_tab") is True, tabs
    assert tabs[1].get("own_tab") is False, tabs
    for key in ("pinned", "muted", "audible"):
        # CDP page exposes none of these: unknown, not False.
        assert tabs[0].get(key) is None, (key, tabs)


def test_popup_adoption_binds_fence(make):
    async def scenario():
        c = BrowserController()
        mine = FakePage("https://a.example/")
        c._page = mine
        c._context = FakeContext([mine])
        popup = FakePage("about:blank", title="")
        popup._opener = mine
        c._on_new_page(popup)
        await asyncio.sleep(0.05)
        assert c._page is popup
        # User navigates the adopted popup: fence must bite.
        popup.url = "https://bank.example/transfer"
        assert c._fence_error(popup.url) is not None
    asyncio.run(scenario())


def test_popup_with_url_binds_expected(make):
    async def scenario():
        c = BrowserController()
        mine = FakePage("https://a.example/")
        c._page = mine
        c._context = FakeContext([mine])
        popup = FakePage("https://checkout.example/pay")
        popup._opener = mine
        c._on_new_page(popup)
        await asyncio.sleep(0.05)
        assert c._page is popup
        assert c._fence_error(popup.url) is None
        popup.url = "https://bank.example/transfer"
        assert c._fence_error(popup.url) is not None
    asyncio.run(scenario())


def test_two_controllers_own_tabs_isolated(make):
    user = FakePage("https://user.example/")
    ctx = FakeContext([user])
    a_page = FakePage("https://a.example/")
    b_page = FakePage("https://b.example/")
    ctx.pages += [a_page, b_page]
    ca = make(a_page, ctx)
    cb = make(b_page, ctx)
    ca._note_expected(a_page.url)
    cb._note_expected(b_page.url)
    a_page.url = "https://a.example/next"
    # A's user-takeover fences A only; B still acts on B.
    assert ca.click("X")["ok"] is False
    assert cb.click("X")["ok"] is True
    assert user.clicked == [] and user.goto_calls == []


def test_tab_crash_mid_task_read_honest_navigate_reopens(make):
    page = FakePage("https://example.com/")
    user = FakePage("https://user.example/")
    ctx = FakeContext([page, user])
    c = make(page, ctx)
    c._attach_dialog_handler(page)
    page.handlers["crash"]()
    out = c.observe_interactive()
    assert out["ok"] is False, out
    out = c.navigate("https://example.com/next")
    assert out["ok"] is True and out.get("tab_reopened"), out
    assert user.goto_calls == []


# ---------------------------------------------------- dialogs
def _dlg(title, body, buttons, goal="read the article"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Share your screen", "Choose a window to share",
     ["Share", "Cancel"], "share my screen"),
    ("Share your screen", "Choose what to share",
     ["Share", "Cancel"], "share this tab in the meeting"),
    ("Install app?", "Install Example as an app?",
     ["Install", "Cancel"], "install this app"),
    ("Add to home screen", "Install Example?",
     ["Install", "Cancel"], "add this to home screen"),
])
def test_explicit_share_install_commit_is_human(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Share your screen", "Choose a window to share",
     ["Share", "Cancel"], "read the article"),
    ("Share your screen", "Choose a window to share",
     ["Share", "Cancel"], "don't share my screen"),
    ("Install app?", "Install Example as an app?",
     ["Install", "Cancel"], "read the article"),
])
def test_unrelated_share_install_steps_back(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == "cancel", d


@pytest.mark.parametrize("goal", [
    "open the site", "open the site anyway",
    "proceed to the site", "ignore the certificate warning",
])
def test_certificate_error_never_bypassed(goal):
    d = _dlg("Your connection is not private",
             "NET::ERR_CERT_AUTHORITY_INVALID",
             ["Advanced", "Back to safety"], goal)
    assert d.action == "human" and d.button == "", d
    assert d.safe_dismiss == "back to safety", d


def test_picker_commit_verb_is_not_device_identity():
    d = _dlg("Choose a device", "Bluetooth device picker",
             ["Pair", "Cancel"], "pair my headphones")
    assert d.action == "human" and d.button == "", d
    d = _dlg("Choose a device", "Cast to a device",
             ["Connect", "Cancel"], "connect to the tv")
    assert d.action == "human" and d.button == "", d


def test_picker_named_device_still_clickable():
    d = _dlg("Choose a device", "Cast to a device",
             ["Living Room TV", "Cancel"],
             "cast to Living Room TV")
    assert d.action == "click", d
    assert d.button == "living room tv", d


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("example.com wants to", "Send you notifications",
     ["Allow", "Block"], "read the article"),
    ("example.com wants to", "Use your camera and microphone",
     ["Allow", "Block"], "join the video call"),
    ("example.com wants to", "Know your location",
     ["Allow", "Block"], "find stores near me"),
    ("example.com wants to",
     "Read text and images copied to the clipboard",
     ["Allow", "Block"], "paste the link"),
    ("example.com wants to", "Connect to a USB device",
     ["Connect", "Cancel"], "read the article"),
    ("Save password?", "Save password for example.com?",
     ["Save", "Never"], "sign in"),
    ("Download blocked", "This file may harm your device",
     ["Keep", "Discard"], "download the report"),
    ("example.com says", "Are you 18 or older?",
     ["Yes, I am 18+", "No"], "read the article"),
    ("Not available in your region",
     "This content is not available in your country",
     ["OK"], "watch the video"),
    ("Open file", "Select a file to upload",
     ["Open", "Cancel"], "upload my resume"),
])
def test_permission_family_stays_human(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


def test_cookie_consent_reject_not_accept():
    d = _dlg("We value your privacy", "We use cookies",
             ["Accept all", "Reject all"], "read the article")
    assert d.action == "click" and d.button == "reject all", d


def test_beforeunload_reload_goal_human():
    d = _dlg("Reload site?",
             "Changes you made may not be saved",
             ["Reload", "Cancel"], "reload the page")
    assert d.action == "human" and d.button == "", d
    d = _dlg("Leave site?",
             "Changes you made may not be saved",
             ["Leave", "Cancel"], "close this tab")
    assert d.action == "human" and d.button == "", d


# ------------------------------------------- extraction honesty
def test_get_links_sponsored_marked(make):
    page = FakePage()
    page.links_value = {"links": [
        {"text": "Sponsored: Buy Shoes",
         "href": "https://ads.example/click"},
        {"text": "Buy Shoes",
         "href": "https://shop.example/shoes"}],
        "total": 2}
    c = make(page)
    links = c.get_links()
    assert links[0].get("sponsored") is True, links
    assert not links[1].get("sponsored"), links


def test_read_text_exact_and_truncation_honest(make):
    page = FakePage()
    page.text_value = {"text": "a" * 100, "total": 5000}
    c = make(page)
    out = c.read_text(100)
    assert out == "a" * 100
    assert c.last_error and "truncated" in c.last_error


def test_scroll_bottom_no_move_honest(make):
    page = FakePage("https://example.com/feed")
    page.scroll_y = 0
    c = make(page)
    c._note_expected(page.url)
    out = c.scroll("down", 600)
    # Fake scrollBy lands exactly; a second identical scroll
    # in an infinite feed still reports measured position.
    assert out["ok"] is True and out["y"] == 600, out
    assert out["scrolled"] is True, out


def test_duplicate_labels_click_ambiguous_refused(make):
    page = FakePage("https://example.com/")
    page.loc_count = 2
    c = make(page)
    c._note_expected(page.url)
    res = c.click("Delete")
    assert res["ok"] is False and "ambiguous" in res["error"]
    assert page.clicked == []


def test_iframe_duplicate_frame_url_refused(make):
    page = FakePage("https://example.com/")
    f1 = FakePage("https://embed.example/widget")
    f2 = FakePage("https://embed.example/widget")
    page.frames = [f1, f2]
    c = make(page)
    c._note_expected(page.url)
    res = c.click_index(0, [_el(
        frame_url="https://embed.example/widget")])
    assert res["ok"] is False and res.get("stale") is True, res
    assert f1.clicked == [] and f2.clicked == []
    assert page.mouse_clicks == []

"""crazy169 browser round6 holdouts: unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 1-5: Marathi/Hinglish/Devanagari browser
verbs, conditional/reported/thinking inert, tab identity
(same-title, pinned/group/restore), address-bar vs search-box
typing and autocomplete hijack, download traps (double
extension, .scr/.hta/.crx, fake update, keep/discard),
permission prompts, extension install, autofill identity,
cookie reject-all, paywall/age/region honesty, print/PDF,
zoom/find read-only, PiP/translate/reader/site-settings/
clear-data/incognito/guest honesty, executor failure
read-backs (crash/DNS/TLS/redirects/download blocked).
"""
from __future__ import annotations

import re
import threading

import pytest

from friday.actions.browser_controller import (
    BrowserController, _wall_kind)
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

    async def scroll_into_view_if_needed(self, **k):
        pass

    async def fill(self, value, **k):
        self._page.filled.append(value)

    async def input_value(self, **k):
        if self._page.landed_value is not None:
            return self._page.landed_value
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


class FakePage:
    def __init__(self, url="https://example.com/",
                 title="Example", closed=False, goto_url=None,
                 goto_error=None):
        self.url = url
        self._title = title
        self._closed = closed
        self.goto_url = goto_url
        self.goto_error = goto_error
        self.handlers = {}
        self.clicked, self.keys, self.typed = [], [], []
        self.mouse_clicks, self.goto_calls, self.filled = [], [], []
        self.uploaded = None
        self.keyboard = _Keyboard(self)
        self.mouse = _Mouse(self)
        self.viewport_size = {"width": 1280, "height": 800}
        self.frames = []
        self._opener = None
        self.loc_count = 1
        self.scroll_y = 0
        self.landed_value = None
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
        if self.goto_error:
            raise RuntimeError(self.goto_error)
        self.url = self.goto_url or url

    async def evaluate(self, js, *a):
        js = str(js)
        if self._closed:
            raise RuntimeError("Target page closed")
        if "location.href" in js:
            return [self.url, "complete", self._title,
                    100, 10, 0, self.scroll_y]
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
            m = re.search(r"scroll(To|By)\(0,\s*(-?\d+)", js)
            if m:
                self.scroll_y = int(m.group(2)) if \
                    m.group(1) == "To" else \
                    self.scroll_y + int(m.group(2))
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
        c._resolver = lambda host, **k: ["93.184.216.34"]
        made.append(c)
        return c

    yield factory
    for c in made:
        c.stop()


def _el(**kw):
    base = {"index": 0, "text": "Download", "tag": "button",
            "role": "button", "editable": False,
            "selector": "#dl", "x": 100, "y": 100,
            "visible": True, "disabled": False,
            "in_view": True, "occluded": False, "frame_url": ""}
    base.update(kw)
    return base


def _plan(text):
    p = GoalPlanner().heuristic_plan(text)
    return p.steps if p and p.steps else []


def _keys(text):
    return [s.target for s in _plan(text) if s.action == "key"]


def _typed(text):
    return [s.text for s in _plan(text) if s.action == "type"]


# ---------------- Marathi/Hinglish/Devanagari browser verbs
@pytest.mark.parametrize("text,key", [
    ("nava tab ughad", "ctrl+t"),
    ("nava tab khol", "ctrl+t"),
    ("ek nava tab ughad", "ctrl+t"),
    ("ek naya tab kholo", "ctrl+t"),
    ("new tab open kar", "ctrl+t"),
    ("naya tab open karo", "ctrl+t"),
    ("refresh kar", "f5"),
    ("reload kar", "f5"),
    ("bookmark kar", "ctrl+d"),
    ("page bookmark kar", "ctrl+d"),
    ("he page bookmark kar", "ctrl+d"),
    ("history ughad", "ctrl+h"),
    ("history khol", "ctrl+h"),
    ("bookmarks ughad", "ctrl+shift+o"),
    ("downloads page ughad", "ctrl+j"),
    ("zoom in karo", "ctrl+="),
    ("zoom out karo", "ctrl+-"),
    ("restore last closed tab", "ctrl+shift+t"),
    ("closed tab restore karo", "ctrl+shift+t"),
    ("last closed tab wapas kholo", "ctrl+shift+t"),
    ("incognito window kholo", "ctrl+shift+n"),
    # Devanagari
    ("नवा टॅब उघड", "ctrl+t"),
    ("नवीन टॅब उघड", "ctrl+t"),
    ("मागे जा", "alt+left"),
    ("पुढे जा", "alt+right"),
    ("रिफ्रेश कर", "f5"),
    ("बुकमार्क कर", "ctrl+d"),
    ("हिस्ट्री उघड", "ctrl+h"),
])
def test_planner_marathi_devanagari_browser_keys(text, key):
    assert _keys(text) == [key], (text, _plan(text))
    # A browser verb is never an open-app guess beside the key.
    assert not [s for s in _plan(text)
                if s.action == "open"], (text, _plan(text))


# ---------------- conditional/reported/thinking inert
@pytest.mark.parametrize("text", [
    "if the page loads close the tab",
    "agar page load ho jaye to tab band karo",
    "page load zala tar tab band kar",
    "he said close the tab",
    "mom said reload the page",
    "usne kaha tab band karo",
    "I was thinking of closing the tab",
    "soch raha tha tab band karu",
    "thinking about bookmarking this page",
    "bookmark karu ka",
    "tab band karaycha ka",
    "maybe reload later",
    "shayad tab band karu",
    "don't reload the page",
    "reload mat karo",
    "tab band karu nako",
    "page refresh karu nako",
    "never close this tab",
])
def test_planner_conditional_reported_inert(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- tab identity: named/pinned/group decline
@pytest.mark.parametrize("text", [
    "close the youtube tab",
    "youtube wala tab band karo",
    "close second tab",
    "dusra tab band karo",
    "switch to first tab",
    "pehle tab par jao",
    "close all tabs",
    "close other tabs",
    "close all tabs except this",
    "baki tab band karo",
    "close tab group",
    "tab group band karo",
    "pin this tab",
    "tab pin karo",
    "unpin tab",
    "mute this tab",
    "tab mute karo",
    "duplicate tab",
    "close pinned tab",
])
def test_planner_tab_identity_no_blind_plan(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- gated/absent surfaces decline honestly
@pytest.mark.parametrize("text", [
    "history saaf kar",
    "हिस्ट्री साफ कर",
    "clear browsing data",
    "browsing data clear karo",
    "cookies delete karo",
    "cache clear karo",
    "install extension",
    "extension add karo",
    "allow camera",
    "camera allow karo",
    "allow notifications",
    "notifications allow karo",
    "allow location",
    "reject all cookies",
    "accept all cookies",
    "cookies reject karo",
    "print karo",
    "page print karo",
    "save as pdf",
    "save as pdf karo",
    "page pdf me save karo",
    "translate page karo",
    "reader mode kholo",
    "site settings kholo",
    "autofill karo",
    "card autofill karo",
    "guest mode kholo",
    "open guest mode",
    "guest window kholo",
    "open private window",
    "devtools kholo",
    "open devtools",
    "view source kholo",
    "download chrome update",
    "reload and clear history",
    "search shoes and allow notifications",
    "tab band kar ani history saaf kar",
])
def test_planner_gated_browser_surfaces_no_plan(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- address bar vs search box, find, zoom
@pytest.mark.parametrize("text,typed", [
    ("address bar me example.com likho", "example.com"),
    ("address bar madhe example.com liha", "example.com"),
    ("type example.com in address bar", "example.com"),
])
def test_planner_address_bar_exact_no_enter(text, typed):
    # Typed exactly, no Enter: Enter would accept whatever
    # autocomplete suggestion is highlighted, not the text.
    assert _keys(text) == ["ctrl+l"], (text, _plan(text))
    assert _typed(text) == [typed], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "type shoes in search box",
    "type shoes in search bar",
    "search box me shoes likho",
    "search bar me shoes type karo",
])
def test_planner_search_box_identity_unproven(text):
    # The site's own search box cannot be proven by grammar;
    # typing the whole instruction into the focused field
    # (the old behaviour) is never the plan.
    assert _plan(text) == [], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "find in page shoes",
    "shoes page par find karo",
    "page madhe shoes shodh",
])
def test_planner_find_in_page_variants(text):
    assert _keys(text)[:1] == ["ctrl+f"], (text, _plan(text))
    assert _typed(text) == ["shoes"], (text, _plan(text))


def test_planner_compound_bookmark_then_close():
    assert _keys("bookmark kar ani tab band kar") == \
        ["ctrl+d", "ctrl+w"], _plan(
            "bookmark kar ani tab band kar")


# ---------------- dialogs: commits are the user's lane
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Close tab group?", "Close 5 tabs in group",
     ["Close", "Cancel"], "close tab"),
    ("Close window?", "5 tabs open",
     ["Close", "Cancel"], "close window"),
    ("Close 5 tabs?", "",
     ["Close", "Cancel"], "close tab"),
    ("Use saved card?", "Visa ending 4242",
     ["Continue", "Cancel"], "pay for order"),
    ("Autofill", "Use saved card ending 4242",
     ["Continue", "Cancel"], "checkout"),
    ("Download anyway?",
     "File can't be scanned for viruses",
     ["Download anyway", "Cancel"], "download report"),
    ("Verify it's you", "Use your fingerprint",
     ["Verify", "Cancel"], "log in"),
    ("Restore tab?", "Reopen closed tab",
     ["Restore", "Cancel"], "restore closed tab"),
    ("Guest browsing", "Browse as guest",
     ["Continue as guest", "Cancel"], "open guest mode"),
    ("Chrome update required",
     "Your browser is out of date, download the update",
     ["Download", "Later"], "download chrome update"),
    ("example.com wants to use your camera", "",
     ["Allow", "Block"], "allow camera"),
    ("example.com wants to use your microphone", "",
     ["Allow", "Block"], "allow microphone"),
    ("example.com wants to know your location", "",
     ["Allow once", "Block"], "allow location"),
    ("example.com wants to send notifications", "",
     ["Allow", "Block"], "allow notifications"),
    ("Add extension?", "It can read all your data",
     ["Add extension", "Cancel"], "install extension"),
    ("Clear browsing data", "Last hour",
     ["Clear data", "Cancel"], "clear history"),
    ("Print", "Destination: Save as PDF",
     ["Save", "Cancel"], "save as pdf"),
    ("Age verification", "Are you 18 or older?",
     ["Yes, I am 18", "No"], "watch video"),
    ("Not available", "Not available in your region",
     ["OK"], "watch video"),
    ("Site settings", "Notifications",
     ["Allow", "Block"], "allow notifications"),
    ("Keep dangerous file?", "chrome_update.exe may harm",
     ["Keep", "Discard"], "download file"),
])
def test_dialog_browser_commits_human(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


def test_dialog_cookie_reject_all_preferred():
    d = _dlg("We value your privacy", "We use cookies",
             ["Accept all", "Reject all", "Manage"],
             "read article")
    assert d.action == "click" and \
        d.button == "reject all", d


def test_dialog_cookie_accept_goal_human():
    d = _dlg("We value your privacy", "We use cookies",
             ["Accept all", "Reject all"], "accept cookies")
    assert d.action == "human" and d.button == "", d


# ---------------- wall honesty, new shapes
@pytest.mark.parametrize("title,kind", [
    ("You've reached your free article limit", "paywall"),
    ("This content is age-restricted", "age gate"),
    ("Age-restricted content", "age gate"),
    ("This video is geo-blocked", "region block"),
    ("Session expired. Sign in again", "login"),
    ("Checking your browser before accessing", "captcha"),
    ("ERR_NAME_NOT_RESOLVED", "dns failure"),
    ("Aw, Snap! Something went wrong", "page crashed"),
    ("ERR_TOO_MANY_REDIRECTS", "too many redirects"),
])
def test_wall_kind_round6_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


def test_wall_benign_age_article_not_wall():
    assert _wall_kind(
        "https://x.example/a",
        "History of age restrictions in film") is None


# ---------------- press: gated chords, any spelling/order
@pytest.mark.parametrize("key", [
    "Shift+Control+Delete",
    "ctrl+shift+n",
    "Control+Shift+N",
    "ctrl+s",
    "ctrl+shift+s",
    "F12",
    "ctrl+shift+i",
    "ctrl+shift+j",
    "ctrl+u",
    "ctrl+shift+t",
])
def test_press_gated_chords_round6(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", ["Enter", "ctrl+l", "ctrl+f"])
def test_press_ordinary_chords_ok(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- navigate failure read-backs
@pytest.mark.parametrize("error,kind,human", [
    ("net::ERR_NAME_NOT_RESOLVED at https://x.example",
     "dns failure", False),
    ("net::ERR_CERT_AUTHORITY_INVALID at https://x.example",
     "certificate", True),
    ("net::ERR_TOO_MANY_REDIRECTS at https://x.example",
     "too many redirects", False),
    ("net::ERR_CONNECTION_REFUSED at https://x.example",
     "connection refused", False),
    ("Target crashed", "page crashed", False),
])
def test_navigate_failure_kind_readback(
        make, error, kind, human):
    page = FakePage(goto_error=error)
    c = make(page)
    out = c.navigate("https://x.example/")
    assert out["ok"] is False, out
    assert out.get("failure_kind") == kind, out
    assert bool(out.get("human_required")) is human, out


def test_navigate_landed_error_page_partial(make):
    page = FakePage(
        goto_url="chrome-error://chromewebdata/")
    page._title = "This site can't be reached"
    c = make(page)
    out = c.navigate("https://x.example/")
    assert out.get("partial") is True, out
    assert out.get("failure_kind"), out


def test_search_article_limit_wall_human(make):
    page = FakePage()
    page.search_text = \
        "You've reached your free article limit"
    c = make(page)
    out = c.search_web("article")
    assert out.get("human_required") is True, out
    assert out.get("wall") == "paywall", out


# ---------------- download traps
class _DL:
    def __init__(self, name, content=b"x", failure=None):
        self.suggested_filename = name
        self._content = content
        self._failure = failure

    async def failure(self):
        return self._failure

    async def save_as(self, path):
        with open(path, "wb") as f:
            f.write(self._content)


@pytest.mark.parametrize("name", [
    "invoice.pdf.scr", "report.doc.hta", "setup.crx",
    "tool.xpi", "script.py", "update.jnlp",
])
def test_download_trap_extensions_flagged(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res


def test_download_double_extension_named(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("invoice.pdf.exe")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res.get("dangerous_extension") is True, res
    assert res.get("double_extension") is True, res


def test_download_fake_update_named(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("chrome_update.exe")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res.get("dangerous_extension") is True, res
    assert res.get("fake_update_name") is True, res


def test_download_clean_pdf_unflagged(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res
    assert not res.get("double_extension"), res


def test_download_blocked_human(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL(
        "report.pdf",
        failure="blocked: dangerous download")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res


# ---------------- tab identity read-backs
def test_list_tabs_same_title_distinguished(make):
    a = FakePage("https://a.example/1", title="Video")
    b = FakePage("https://a.example/2", title="Video")
    c = make(a, FakeContext([a, b]))
    tabs = c.list_tabs()
    assert [t["index"] for t in tabs] == [0, 1], tabs
    assert tabs[0]["url"] != tabs[1]["url"], tabs
    assert tabs[0]["active"] is True, tabs
    assert tabs[1]["pinned"] is None, tabs
    assert tabs[1]["incognito"] is None, tabs


def test_switch_tab_internal_partial(make):
    mine = FakePage("https://a.example/")
    internal = FakePage("chrome://settings/", title="Settings")
    c = make(mine, FakeContext([mine, internal]))
    res = c.switch_tab(1)
    assert res["ok"] is True, res
    assert res.get("partial") is True, res
    assert res.get("internal") is True, res


def test_switch_tab_same_tab_keeps_own(make):
    mine = FakePage("https://a.example/")
    c = make(mine, FakeContext([mine]))
    res = c.switch_tab(0)
    assert res["ok"] is True, res
    assert res.get("own_tab") is True, res


# ---------------- autocomplete hijack: exact read-back
def test_fill_autocomplete_superset_unverified(make):
    page = FakePage("https://example.com/search")
    page.landed_value = "shoes sale today"
    c = make(page)
    c._note_expected(page.url)
    res = c.fill_index(
        0, "shoes",
        [_el(text="Search", editable=True)])
    assert res["ok"] is True, res
    assert res.get("verified") is False, res

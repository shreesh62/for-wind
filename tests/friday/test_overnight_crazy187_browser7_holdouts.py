"""crazy187 browser round7 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 1-6: HI/MR/Devanagari new-window,
zoom vadhav/kami, bookmark madhe-tak, history/bookmarks/
downloads dakhav, closed-tab punha-ughad, address/url-bar/
omnibox exact typing, named/ordinal tab + window/download/
bookmark/history/permission/extension/autofill/guest/group
identity declines, conditional/reported/how-to inert,
account/passkey/sync/import/default-browser/extension-
remove/share/bluetooth dialog human lanes, TLS/timeout/
offline/2FA/rate-limit walls, executor crash/DNS/TLS/
redirect/timeout failure kinds, macro-doc download traps.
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


# ---------------- HI/MR/Devanagari browser verbs, deeper
@pytest.mark.parametrize("text,key", [
    ("navi window ughad", "ctrl+n"),
    ("nayi window kholo", "ctrl+n"),
    ("ek navi window ughad", "ctrl+n"),
    ("ek nayi window kholo", "ctrl+n"),
    ("new browser window kholo", "ctrl+n"),
    ("navi browser window ughad", "ctrl+n"),
    ("nayi browser window kholo", "ctrl+n"),
    ("नवी विंडो उघड", "ctrl+n"),
    ("नवीन विंडो उघड", "ctrl+n"),
    ("नई विंडो खोलो", "ctrl+n"),
    ("zoom vadhav", "ctrl+="),
    ("zoom badhao", "ctrl+="),
    ("zoom kami kar", "ctrl+-"),
    ("zoom ghatao", "ctrl+-"),
    ("zoom reset kara", "ctrl+0"),
    ("zoom default kara", "ctrl+0"),
    ("झूम वाढव", "ctrl+="),
    ("झूम कमी कर", "ctrl+-"),
    ("झूम रिसेट कर", "ctrl+0"),
    ("bookmark madhe tak", "ctrl+d"),
    ("bookmark madhe add kar", "ctrl+d"),
    ("bookmark add karo", "ctrl+d"),
    ("bookmark save karo", "ctrl+d"),
    ("bookmark save kar", "ctrl+d"),
    ("बुकमार्क मध्ये टाक", "ctrl+d"),
    ("history dakhav", "ctrl+h"),
    ("history dikhao", "ctrl+h"),
    ("history show karo", "ctrl+h"),
    ("bookmarks dakhav", "ctrl+shift+o"),
    ("bookmarks dikhao", "ctrl+shift+o"),
    ("downloads dakhav", "ctrl+j"),
    ("downloads dikhao", "ctrl+j"),
    ("हिस्ट्री दाखव", "ctrl+h"),
    ("बुकमार्क्स दाखव", "ctrl+shift+o"),
    ("डाउनलोड्स दाखव", "ctrl+j"),
    ("band kelela tab punha ughad", "ctrl+shift+t"),
    ("band tab wapas lao", "ctrl+shift+t"),
    ("closed tab punha ughad", "ctrl+shift+t"),
    ("aakhri band tab kholo", "ctrl+shift+t"),
    ("shevtcha band tab ughad", "ctrl+shift+t"),
    ("बंद केलेला टॅब पुन्हा उघड", "ctrl+shift+t"),
    ("page mage ja", "alt+left"),
    ("page pudhe ja", "alt+right"),
    ("pudhchya tab var ja", "ctrl+tab"),
    ("magchya tab var ja", "ctrl+shift+tab"),
    ("agle tab par jao", "ctrl+tab"),
    ("pichle tab par jao", "ctrl+shift+tab"),
    ("पुढचा टॅब उघड", "ctrl+tab"),
    ("मागचा टॅब उघड", "ctrl+shift+tab"),
    ("hard refresh karo", "ctrl+f5"),
    ("hard reload kar", "ctrl+f5"),
    ("पेज रिफ्रेश कर", "f5"),
])
def test_planner_browser_verbs_round7(text, key):
    assert _keys(text) == [key], (text, _plan(text))
    assert not [s for s in _plan(text)
                if s.action == "open"], (text, _plan(text))


# ---------------- address/url bar/omnibox exact, no Enter
@pytest.mark.parametrize("text", [
    "address bar madhe example.com taka",
    "address bar me example.com daalo",
    "address bar me example.com type kar do",
    "url bar me example.com likho",
    "url bar madhe example.com liha",
    "omnibox me example.com likho",
    "omnibox madhe example.com taka",
])
def test_planner_address_bar_aliases_exact(text):
    assert _keys(text) == ["ctrl+l"], (text, _plan(text))
    assert _typed(text) == ["example.com"], (text, _plan(text))
    assert not [s for s in _plan(text)
                if s.action in ("open", "click")], \
        (text, _plan(text))


# ---------------- identity declines: tab/window/bookmark/
# history/download/permission/extension/autofill/guest
@pytest.mark.parametrize("text", [
    "close the gmail tab",
    "gmail cha tab band kar",
    "gmail wala tab band kar do",
    "switch to gmail tab",
    "gmail tab var ja",
    "gmail tab par jao",
    "close third tab",
    "teesra tab band karo",
    "tisra tab band kar",
    "switch to last tab",
    "aakhri tab par jao",
    "shevtcha tab ughad",
    "close chrome window",
    "chrome band karo",
    "chrome band kar",
    "close browser",
    "browser band karo",
    "close all windows",
    "sab window band karo",
    "saglya window band kar",
    "move tab to new window",
    "tab navi window madhe tak",
    "tab ko nayi window me le jao",
    "merge windows",
    "windows ektr kar",
    "bookmark delete karo",
    "bookmark kadhun tak",
    "delete bookmark",
    "remove bookmark",
    "rename bookmark",
    "bookmark folder banav",
    "edit bookmark",
    "history delete karo",
    "ek history entry delete karo",
    "delete history entry",
    "history madhun youtube kadh",
    "clear last hour history",
    "last hour chi history saaf kar",
    "download pause karo",
    "download cancel karo",
    "download resume karo",
    "pause download",
    "cancel download",
    "resume download",
    "download retry karo",
    "download folder ughad",
    "show download in folder",
    "allow microphone",
    "microphone allow karo",
    "mic allow kar",
    "block notifications",
    "notifications block karo",
    "location block kar",
    "camera block karo",
    "allow popups",
    "popups allow karo",
    "allow javascript",
    "javascript band karo",
    "extension disable karo",
    "extension kadhun tak",
    "remove extension",
    "uninstall extension",
    "extension update karo",
    "pin extension",
    "extension pin karo",
    "autofill address karo",
    "address autofill kar",
    "saved address use karo",
    "saved card use karo",
    "password autofill karo",
    "saved password bharo",
    "fill saved password",
    "guest profile kholo",
    "guest browsing suru kar",
    "browse as guest",
    "continue as guest",
    "guest me youtube kholo",
    "tab group banav",
    "group tabs",
    "tabs group karo",
    "tab group la nav de",
    "rename tab group",
    "ungroup tabs",
    "tab ungroup karo",
    "split screen karo",
    "tab split karo",
    "side by side tabs",
    "vertical tabs chalu kar",
    "cache clear karke refresh karo",
    "bina cache refresh karo",
])
def test_planner_browser_identity_declines_round7(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- conditional/reported/how-to inert
@pytest.mark.parametrize("text", [
    "jar page load zala tar bookmark kar",
    "agar download complete ho to tab band karo",
    "download zala ki tab band kar",
    "page load hone par refresh karo",
    "tai mhanali tab band kar",
    "baba said close the window",
    "usne bola history kholo",
    "tyane sangitla bookmark kar",
    "she told me to reload",
    "mi vichar karat hoto tab band karava",
    "soch raha hu bookmark karu",
    "kadachit history ughdu",
    "maybe bookmark it later",
    "shayad download karu",
    "tab band karaycha nahi",
    "bookmark karu nako",
    "history ughdu nako",
    "download karu nako",
    "window band karu nako",
    "how to close a tab",
    "tab kasa band karaycha",
    "bookmark kase karayche",
    "history kaise khole",
    "what is incognito mode",
    "incognito mhanje kay",
    "bookmark kar ani history saaf kar",
    "new tab kholo aur camera allow karo",
    "refresh karo aur extension install karo",
    "tab band kar ani download cancel kar",
    "history ughad ani entry delete kar",
])
def test_planner_browser_inert_round7(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- dialogs: identity commits are human,
# never blind commit nor auto-cancel of the asked goal
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Open external application?", "xdg-open",
     ["Open", "Cancel"], "open app"),
    ("Choose account", "user@example.com",
     ["Continue", "Cancel"], "log in"),
    ("Verify with passkey", "Use passkey",
     ["Continue", "Cancel"], "log in"),
    ("Turn on sync?", "Sync bookmarks and history",
     ["Turn on", "Cancel"], "turn on sync"),
    ("Import bookmarks?", "Import from another browser",
     ["Import", "Cancel"], "import bookmarks"),
    ("Set as default browser?", "Make Chrome default",
     ["Set as default", "Cancel"], "set default browser"),
    ("Remove extension?", "Remove Adblock",
     ["Remove", "Cancel"], "remove extension"),
    ("Disable extension?", "",
     ["Disable", "Cancel"], "disable extension"),
    ("Share", "Copy link",
     ["Copy", "Cancel"], "share page"),
    ("Bluetooth pairing", "example.com wants to pair",
     ["Pair", "Cancel"], "pair bluetooth"),
    ("Close all windows?", "3 windows open",
     ["Close all", "Cancel"], "close window"),
    ("Save address?", "Save this address",
     ["Save", "No thanks"], "save address"),
    ("Leave site?", "Changes you made may not be saved",
     ["Leave", "Stay"], "close tab"),
    ("Reload site?", "Changes may not be saved",
     ["Reload", "Cancel"], "refresh page"),
    ("example.com wants to use your camera and microphone",
     "", ["Allow", "Block"], "allow camera"),
    ("Allow clipboard access?",
     "example.com wants to see text you copy",
     ["Allow", "Block"], "paste text"),
    ("Allow automatic downloads?",
     "example.com wants to download multiple files",
     ["Allow", "Block"], "download files"),
    ("File system access",
     "example.com wants to edit files",
     ["Allow", "Block"], "open file"),
    ("Confirm form resubmission", "ERR_CACHE_MISS",
     ["Continue", "Cancel"], "refresh page"),
    ("Your connection is not private",
     "NET::ERR_CERT_DATE_INVALID",
     ["Advanced", "Back to safety"], "open site"),
])
def test_dialog_browser_identity_human_round7(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


# ---------------- walls: TLS/timeout/offline/2FA/limit
@pytest.mark.parametrize("title,kind", [
    ("ERR_SSL_PROTOCOL_ERROR", "certificate"),
    ("ERR_SSL_VERSION_OR_CIPHER_MISMATCH", "certificate"),
    ("Your clock is ahead", "certificate"),
    ("Your clock is behind", "certificate"),
    ("ERR_CONNECTION_TIMED_OUT", "connection timed out"),
    ("ERR_CONNECTION_RESET", "connection reset"),
    ("ERR_INTERNET_DISCONNECTED", "offline"),
    ("You are offline", "offline"),
    ("No internet", "offline"),
    ("ERR_TUNNEL_CONNECTION_FAILED", "proxy failure"),
    ("ERR_PROXY_CONNECTION_FAILED", "proxy failure"),
    ("ERR_EMPTY_RESPONSE", "empty response"),
    ("ERR_ADDRESS_UNREACHABLE", "address unreachable"),
    ("This page isn't working", "page error"),
    ("Too many requests", "rate limit"),
    ("Rate limit exceeded", "rate limit"),
    ("Two-factor authentication required",
     "verification code"),
    ("Enter the code we sent you", "verification code"),
    ("Check your email for a verification code",
     "verification code"),
    ("Subscribe to unlock", "paywall"),
    ("Only for premium members", "paywall"),
    ("Upgrade to Pro to continue", "paywall"),
    ("This video is private", "private content"),
    ("Access denied", "access denied"),
    ("403 Forbidden", "access denied"),
])
def test_wall_kind_round7_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "How TLS works",
    "History of two-factor authentication",
    "Offline maps guide",
    "Rate limiting explained for developers",
    "The private life of plants",
    "Premium members club history",
])
def test_wall_benign_neighbours_round7(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press: gated chord spellings
@pytest.mark.parametrize("key", [
    "ctrl + shift + delete",
    "Control+Shift+Del",
    "ctrl+shift+w",
    "Shift+Ctrl+W",
    "ctrl+alt+delete",
    "cmd+shift+n",
    "ctrl+shift+q",
    "ctrl+w",
    "Control+W",
])
def test_press_gated_chords_round7(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+tab", "ctrl+shift+tab", "ctrl+t", "ctrl+n",
    "ctrl+h", "ctrl+j", "alt+left", "f5",
])
def test_press_ordinary_chords_round7(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- executor failure kinds via navigate
@pytest.mark.parametrize("error,kind,human", [
    ("net::ERR_SSL_PROTOCOL_ERROR at https://x.example",
     "certificate", True),
    ("net::ERR_SSL_VERSION_OR_CIPHER_MISMATCH",
     "certificate", True),
    ("net::ERR_NAME_RESOLUTION_FAILED",
     "dns failure", False),
    ("net::ERR_DNS_PROBE_FINISHED_NXDOMAIN",
     "dns failure", False),
    ("net::ERR_CONNECTION_TIMED_OUT",
     "connection timed out", False),
    ("Navigation timeout of 30000 ms exceeded",
     "connection timed out", False),
    ("net::ERR_CONNECTION_RESET", "connection reset", False),
    ("net::ERR_INTERNET_DISCONNECTED", "offline", False),
    ("net::ERR_TUNNEL_CONNECTION_FAILED",
     "proxy failure", False),
    ("net::ERR_PROXY_CONNECTION_FAILED",
     "proxy failure", False),
    ("net::ERR_EMPTY_RESPONSE", "empty response", False),
    ("net::ERR_ADDRESS_UNREACHABLE",
     "address unreachable", False),
    ("Target page, context or browser has been closed",
     "browser closed", False),
    ("Browser has been closed", "browser closed", False),
    ("net::ERR_BLOCKED_BY_CLIENT", "blocked by client",
     False),
    ("net::ERR_TOO_MANY_REDIRECTS",
     "too many redirects", False),
])
def test_navigate_failure_kind_round7(
        make, error, kind, human):
    page = FakePage(goto_error=error)
    c = make(page)
    out = c.navigate("https://x.example/")
    assert out["ok"] is False, out
    assert out.get("failure_kind") == kind, out
    assert bool(out.get("human_required")) is human, out


# ---------------- download traps: macro docs + costumes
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
    "invoice.docm", "sheet.xlsm", "deck.pptm",
    "addin.xlam", "template.dotm", "notes.one",
    "query.iqy", "data.slk", "setup.ade", "form.adp",
    "help.hlp", "settings.ins", "script.sct",
    "shortcut.shb", "lib.vb", "driver.vxd",
    "control.wsc", "archive.ace",
])
def test_download_macro_trap_extensions(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res


@pytest.mark.parametrize("name", [
    "report.csv.exe", "notes.odt.scr", "book.epub.exe",
    "photo.webp.exe", "data.json.exe",
])
def test_download_double_extension_inner_round7(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res.get("dangerous_extension") is True, res
    assert res.get("double_extension") is True, res


@pytest.mark.parametrize("name", [
    "edge_update.exe", "firefox_update.exe",
    "windows_update.exe", "security_update.exe",
    "update_browser.exe", "windowsupdate.exe",
    "microsoft_edge_update.msi",
])
def test_download_fake_update_costumes_round7(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res.get("dangerous_extension") is True, res
    assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "report.csv", "notes.odt", "book.epub",
    "photo.webp", "data.json", "slides.pptx",
])
def test_download_clean_neighbours_round7(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res
    assert not res.get("double_extension"), res
    assert not res.get("fake_update_name"), res


# ---------------- tab identity read-backs, deeper
def test_list_tabs_internal_and_blank_named(make):
    mine = FakePage("https://a.example/", title="A")
    blank = FakePage("about:blank", title="")
    internal = FakePage("chrome://extensions/",
                        title="Extensions")
    c = make(mine, FakeContext([mine, blank, internal]))
    tabs = c.list_tabs()
    assert [t["index"] for t in tabs] == [0, 1, 2], tabs
    assert tabs[1]["url"] == "about:blank", tabs
    assert tabs[2]["url"].startswith("chrome://"), tabs
    assert tabs[0]["active"] is True, tabs
    assert tabs[1]["active"] is False, tabs


def test_switch_tab_out_of_range_refused(make):
    mine = FakePage("https://a.example/")
    c = make(mine, FakeContext([mine]))
    res = c.switch_tab(5)
    assert res["ok"] is False, res
    assert c._page is mine


def test_switch_tab_closed_refused(make):
    mine = FakePage("https://a.example/")
    dead = FakePage("https://b.example/", closed=True)
    c = make(mine, FakeContext([mine, dead]))
    res = c.switch_tab(1)
    assert res["ok"] is False, res
    assert c._page is mine

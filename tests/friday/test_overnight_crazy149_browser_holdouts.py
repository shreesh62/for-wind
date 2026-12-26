"""crazy149 browser round5 holdouts: unseen adversarial shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Rules: secret/PII URL identity in every spelling (double-encoded
keys, bearer/csrf/sessionid/client_id/account/dob, path-segment
credentials, semicolon query); PII search shapes (grouped
Aadhaar/card, PAN, UPI, parenthesised phone); wall honesty
(certificate/members/login/age/region/subscribe); sponsored
variants; private-host inet_aton spellings; userinfo/punycode
navigate warnings; search landed-engine/wall identity and
dangerous link schemes; credential-file/duplicate upload
refusal; script-bearing download extensions; gated key chords
and secret typing; planner exact search engine, browser-chrome
surfaces never open-app, gated compound tails never swallowed
into a query/open-list, clear-pronoun never field-cleared,
direct-site @/scheme spoof never truncated to the brand;
dialog commits (translate/open-app/share/site-settings/
bookmark/download-manager/autofill-continue) human.
Absent lanes (pin/mute/duplicate/zoom-to/pause-download/
autofill/cookie-accept/print/translate/reader/extension/
clear-data/copy-link) decline honestly, never fake a key.
"""
from __future__ import annotations

import os
import re
import threading

import pytest

from friday.actions.browser_controller import (
    BrowserController, _pii_query, _private_host, _redact_url,
    _sponsored_text, _wall_kind)
from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog

SECRET = "abc123secretvalue"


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
                 title="Example", closed=False, goto_url=None):
        self.url = url
        self._title = title
        self._closed = closed
        self.goto_url = goto_url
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


def _targets(text):
    return [str(s.target) for s in _plan(text)]


# ---------------- secret/PII URL identity, every spelling
@pytest.mark.parametrize("url", [
    f"https://x.example/r?bearer={SECRET}&id=7",
    f"https://x.example/r?csrf={SECRET}&id=7",
    f"https://x.example/r?client_id={SECRET}&id=7",
    f"https://x.example/r?sessionid={SECRET}&id=7",
    f"https://x.example/r?PHPSESSID={SECRET}&id=7",
    "https://x.example/r?account_number=123456789&id=7",
    "https://x.example/r?dob=2000-01-01&id=7",
    "https://x.example/r?user_email=test@example.com&id=7",
    "https://x.example/r?contact_phone=9876543210&id=7",
    f"https://x.example/r?%2574oken={SECRET}&id=7",
    f"https://x.example/r?a=1;token={SECRET}&id=7",
    f"https://x.example/token/{SECRET}?id=7",
])
def test_redact_url_new_spellings(url):
    out = _redact_url(url)
    assert SECRET not in out, out
    assert "123456789" not in out and "2000-01-01" not in out
    assert "test@example.com" not in out, out
    assert "9876543210" not in out, out
    assert "id=7" in out, out


def test_redact_url_identity_still_kept():
    out = _redact_url("https://x.example/watch?v=abc&id=7&q=shoes")
    assert "v=abc" in out and "q=shoes" in out, out


@pytest.mark.parametrize("query", [
    "1234 5678 9012", "4111 1111 1111 1111",
    "4111-1111-1111-1111", "ABCDE1234F", "name@okhdfcbank",
    "call (98765) 43210", "call 98765.43210",
])
def test_pii_query_shapes(query):
    assert _pii_query(query) is True, query


def test_search_web_pii_shapes_never_sent(make):
    for query in ("call (98765) 43210", "ABCDE1234F",
                  "1234 5678 9012"):
        page = FakePage()
        c = make(page)
        out = c.search_web(query)
        assert out["ok"] is False, (query, out)
        assert page.goto_calls == [], query


# ---------------- wall / sponsored / private identity
@pytest.mark.parametrize("title,kind", [
    ("Your connection is not private", "certificate"),
    ("NET::ERR_CERT_AUTHORITY_INVALID", "certificate"),
    ("Members only", "paywall"),
    ("Subscribe for unlimited access", "paywall"),
    ("Please log in", "login"),
    ("You must be 18 or older", "age gate"),
    ("Not available in India", "region block"),
])
def test_wall_kind_new_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


def test_wall_benign_article_not_wall():
    assert _wall_kind(
        "https://x.example/a", "History of subscriptions") is None


@pytest.mark.parametrize("text", [
    "Paid partnership Shoes", "Affiliate link Shoes",
    "विज्ञापन Shoes"])
def test_sponsored_new_shapes(text):
    assert _sponsored_text(text) is True, text


@pytest.mark.parametrize("host", [
    "0x7f.0.0.1", "2130706433",
    "metadata.google.internal", "100.64.0.1", "[::1]",
    "router.internal"])
def test_private_host_spellings(host):
    assert _private_host(host) is True, host


@pytest.mark.parametrize("host", ["example.com", "8.8.8.8"])
def test_private_host_public(host):
    assert _private_host(host) is False, host


# ---------------- navigate identity warnings
def test_navigate_userinfo_spoof_refused(make):
    page = FakePage(goto_url="https://evil.example/")
    c = make(page)
    out = c.navigate("https://youtube.com@evil.example/")
    assert out["ok"] is False, out
    assert page.goto_calls == [], out


def test_navigate_punycode_redirect_warning(make):
    page = FakePage(goto_url="https://xn--paypl-7ve.example/")
    c = make(page)
    out = c.navigate("https://example.com/")
    assert out.get("partial") is True, out
    assert out.get("punycode_host") is True, out


def test_navigate_redirect_cert_wall_human(make):
    page = FakePage(goto_url="https://example.com/login")
    page._title = "Your connection is not private"
    c = make(page)
    out = c.navigate("https://example.com/article")
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out


# ---------------- search landed identity / link schemes
def test_search_redirect_login_wall_human(make):
    page = FakePage(goto_url="https://duckduckgo.com/login")
    c = make(page)
    out = c.search_web("shoes")
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out
    assert out.get("wall") == "login", out


def test_search_redirect_off_engine_partial(make):
    page = FakePage(goto_url="https://ads.example/landing")
    c = make(page)
    out = c.search_web("shoes")
    assert out.get("partial") is True, out
    assert "off the engine" in str(
        out.get("perception_error", "")), out


def test_search_paywall_text_human(make):
    page = FakePage()
    page.search_text = "Subscribe to continue reading"
    c = make(page)
    out = c.search_web("article")
    assert out.get("human_required") is True, out
    assert out.get("wall") == "paywall", out


def test_search_dangerous_link_schemes_dropped(make):
    page = FakePage()
    page.links_value = [
        {"text": "Click here now", "href": "javascript:alert(1)"},
        {"text": "Real result", "href": "https://shop.example/"}]
    c = make(page)
    out = c.search_web("shoes")
    assert "javascript:" not in str(out), out
    assert len(out["links"]) == 1, out


def test_get_links_dangerous_scheme_blanked(make):
    page = FakePage()
    page.links_value = {"links": [
        {"text": "Click", "href": "javascript:alert(1)"},
        {"text": "Shop", "href": "https://shop.example/"}],
        "total": 2}
    c = make(page)
    links = c.get_links()
    assert links[0]["href"] == "", links
    assert links[1]["href"] == "https://shop.example/", links


# ---------------- upload / download exactness
class _DL:
    def __init__(self, name, content=b"x"):
        self.suggested_filename = name
        self._content = content

    async def failure(self):
        return None

    async def save_as(self, path):
        with open(path, "wb") as f:
            f.write(self._content)


@pytest.mark.parametrize("name", [
    ".env", ".env.local", "id_rsa", "key.pem"])
def test_upload_credential_file_refused(make, tmp_path, name):
    src = tmp_path / name
    src.write_bytes(b"x")
    page = FakePage("https://example.com/up")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file([str(src)])
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.uploaded is None


def test_upload_duplicate_file_refused(make, tmp_path):
    src = tmp_path / "resume.txt"
    src.write_bytes(b"x")
    page = FakePage("https://example.com/up")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file([str(src), str(src)])
    assert res["ok"] is False, res
    assert page.uploaded is None


def test_upload_clean_file_ok(make, tmp_path):
    src = tmp_path / "resume.txt"
    src.write_bytes(b"x")
    page = FakePage("https://example.com/up")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file([str(src)])
    assert res["ok"] is True, res
    assert page.uploaded == [str(src)]


@pytest.mark.parametrize("name", [
    "page.mhtml", "page.xhtml", "help.chm", "tool.msc",
    ".env"])
def test_download_script_shapes_flagged(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res


# ---------------- gated chords / secret typing / scroll
@pytest.mark.parametrize("key", [
    "Control+Shift+Delete", "Control+P", "Alt+F4"])
def test_press_gated_chords_refused(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


def test_press_ordinary_key_ok(make):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press("Enter")
    assert res["ok"] is True, res
    assert page.keys == ["Enter"]


def test_type_secret_labelled_refused(make):
    page = FakePage("https://example.com/form")
    c = make(page)
    c._note_expected(page.url)
    res = c.type_text("password is hunter2secret")
    assert res["ok"] is False, res
    assert "hunter2secret" not in str(res), res
    assert page.typed == []


def test_scroll_no_movement_honest(make):
    page = FakePage("https://example.com/")
    page.scroll_y = 500
    c = make(page)
    c._note_expected(page.url)
    # Fake scrollBy sets absolute; down 0 amount = no move.
    res = c.scroll("down", 0)
    assert res["scrolled"] is False, res


def test_switch_tab_closed_identity_kept(make):
    mine = FakePage("https://a.example/")
    dead = FakePage("https://b.example/", closed=True)
    c = make(mine, FakeContext([mine, dead]))
    res = c.switch_tab(1)
    assert res["ok"] is False, res
    assert c._page is mine
    tabs = c.list_tabs()
    assert tabs[1]["closed"] is True, tabs
    assert tabs[1]["pinned"] is None, tabs
    assert tabs[1]["muted"] is None, tabs


# ---------------- dialogs: new commit shapes human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Translate this page?", "Hindi to English",
     ["Translate", "Nope"], "translate this page"),
    ("Open app?", "Open in Zoom app",
     ["Open app", "Cancel"], "join meeting"),
    ("Share", "Share this page",
     ["Copy link", "Cancel"], "copy link"),
    ("Site settings", "Notifications",
     ["Allow", "Block"], "allow notifications"),
    ("Bookmark added", "Edit bookmark",
     ["Done", "Remove"], "remove bookmark"),
    ("Pause download?", "report.pdf",
     ["Pause", "Cancel"], "pause the download"),
    ("Autofill", "Use saved address",
     ["Continue", "Cancel"], "autofill my address"),
])
def test_dialog_new_commit_shapes_human(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


# ---------------- planner: exact search engine
@pytest.mark.parametrize("text,url", [
    ("search shoes on bing", "https://www.bing.com/search?q=shoes"),
    ("search shoes using duckduckgo",
     "https://duckduckgo.com/html/?q=shoes"),
    ("search for shoes on yahoo",
     "https://search.yahoo.com/search?p=shoes"),
    ("bing search shoes", "https://www.bing.com/search?q=shoes"),
    ("bing par shoes search karo",
     "https://www.bing.com/search?q=shoes"),
    ("shoes bing par search karo",
     "https://www.bing.com/search?q=shoes"),
    ("google par shoes search karo",
     "https://www.google.com/search?q=shoes"),
])
def test_planner_search_engine_exact(text, url):
    assert _targets(text) == [url], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "search shoes and clear history",
    "search shoes and delete cookies",
    "search shoes and accept cookies",
    "open history and clear it",
    "clear it",
    "open youtube.com@evil.com",
    "open view-source:https://example.com",
    "search call (98765) 43210",
])
def test_planner_gated_tail_never_swallowed(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- planner: browser surfaces / keys
@pytest.mark.parametrize("text,key", [
    ("open downloads page", "ctrl+j"),
    ("open download manager", "ctrl+j"),
    ("open new window", "ctrl+n"),
    ("new window", "ctrl+n"),
    ("next tab", "ctrl+tab"),
    ("zoom in", "ctrl+="),
    ("bookmark this page", "ctrl+d"),
])
def test_planner_browser_surface_keys(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "open reader mode", "open reader view",
    "open print preview",
    # Absent lanes decline, never fake a key/app.
    "pin this tab", "mute this tab", "duplicate this tab",
    "accept all cookies", "allow notifications",
    "print this page", "translate this page to hindi",
    "don't reload", "tab pin karo", "download pause karo",
])
def test_planner_absent_or_gated_no_plan(text):
    assert _plan(text) == [], (text, _plan(text))


@pytest.mark.parametrize("text,keys", [
    ("reload and pause the video", ["f5"]),
    ("next tab and pause video", ["ctrl+tab"]),
    ("zoom in and play video", ["ctrl+="]),
    ("pause video and reload", ["f5"]),
])
def test_planner_compound_browser_media(text, keys):
    assert _keys(text) == keys, (text, _plan(text))
    assert any(s.action == "media" for s in _plan(text)), text


def test_planner_downloads_folder_still_folder():
    steps = _plan("open downloads folder")
    assert steps and steps[0].action == "open", steps
    assert "Downloads" in str(steps[0].target), steps


def test_download_dest_isolated(tmp_path):
    assert os.listdir(tmp_path) == []

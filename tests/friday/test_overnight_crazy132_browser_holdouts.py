"""crazy132 browser round4 holdouts: unseen adversarial shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
General rules probed: secret/PII query values never echo in any
result shape (click/press/observe/tabs/search links) whatever
the parameter spelling; the stale-tab fence is origin-exact
(port included); an ambiguous live re-location is never
coordinate-clicked/filled/downloaded; download/upload share
the stale-observation fence; fill verification is exact
read-back, not substring; dangerous/script-bearing downloads
and zero-byte downloads are flagged partial; bidi filename
spoofing is stripped; a closed popup is never adopted and a
popup from an adopted user tab stays adopted, not "own"; a
redirect to a private/loopback address is human partial;
sponsored identity is marked in every link shape; planner
constraints (incognito/private, click veto tails, browser-data
clear, secret typing, PII search) are honoured or honestly
unplanned, never silently dropped; EN/HI/MR/Devanagari tab
verbs plan the browser key, never an app of that name.
"""
from __future__ import annotations

import asyncio
import os
import re
import threading

import pytest

from friday.actions.browser_controller import (
    BrowserController, _redact_url)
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
        if self._page.click_nav:
            self._page.url = self._page.click_nav

    async def scroll_into_view_if_needed(self, **k):
        pass

    async def fill(self, value, **k):
        self._page.filled.append(
            value + self._page.fill_suffix)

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
    def __init__(self, url="https://example.com/",
                 title="Example", closed=False, goto_url=None):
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
        self.fill_suffix = ""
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
        c._resolver = lambda host, **k: ["93.184.216.34"]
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


def _plan(text):
    p = GoalPlanner().heuristic_plan(text)
    return p.steps if p and p.steps else []


def _keys(text):
    return [s.target for s in _plan(text) if s.action == "key"]


# --------------------------- secret/PII query echo fence
@pytest.mark.parametrize("pair", [
    f"pwd={SECRET}", f"pass={SECRET}", f"%74oken={SECRET}",
    f"token%5B%5D={SECRET}", f"authToken={SECRET}",
    f"refreshToken={SECRET}", "otp_code=482916",
    "verification_code=482916", f"client-secret={SECRET}",
    "email=test@example.com", "phone=9876543210",
    "mobile=9876543210", "aadhaar=123456789012",
])
def test_redact_url_secret_spellings(pair):
    out = _redact_url(f"https://x.example/r?{pair}&id=7")
    assert SECRET not in out and "482916" not in out, out
    assert "test@example.com" not in out, out
    assert "9876543210" not in out, out
    assert "123456789012" not in out, out
    assert "id=7" in out, out


def test_redact_url_identity_params_kept():
    out = _redact_url("https://x.example/watch?v=abc123&id=7"
                      "&q=shoes&page=2")
    assert "v=abc123" in out and "q=shoes" in out, out


@pytest.mark.parametrize("op", [
    "click", "click_index", "click_xy", "press",
    "current_url", "list_tabs", "observe", "switch"])
def test_secret_query_never_echoed(make, op):
    url = f"https://example.com/reset?token={SECRET}&id=7"
    page = FakePage(url)
    other = FakePage(url)
    c = make(page, FakeContext([page, other]))
    c._note_expected(url)
    if op == "click":
        out = c.click("Next")
    elif op == "click_index":
        out = c.click_index(0, [_el()])
    elif op == "click_xy":
        out = c.click_xy(100, 100)
    elif op == "press":
        out = c.press("Enter")
    elif op == "current_url":
        out = c.current_url()
    elif op == "list_tabs":
        out = c.list_tabs()
    elif op == "observe":
        out = c.observe_interactive()
    else:
        out = c.switch_tab(1)
    assert SECRET not in str(out), (op, out)


def test_search_links_secret_href_and_sponsored(make):
    page = FakePage()
    page.search_text = "plenty of results here"
    page.links_value = [
        {"text": "Sponsored: Buy Shoes",
         "href": f"https://ads.example/c?token={SECRET}"},
        {"text": "Buy Shoes",
         "href": f"https://shop.example/s?token={SECRET}"}]
    c = make(page)
    out = c.search_web("shoes")
    assert SECRET not in str(out), out
    assert out["links"][0].get("sponsored") is True, out
    assert not out["links"][1].get("sponsored"), out


@pytest.mark.parametrize("text", [
    "Ad Buy Shoes", "[Ad] Buy Shoes", "Promoted: Buy Shoes",
    "Buy Shoes - Sponsored", "Sponsored Buy Shoes",
    "Advertisement: Buy Shoes"])
def test_get_links_sponsored_variants(make, text):
    page = FakePage()
    page.links_value = {"links": [
        {"text": text, "href": "https://ads.example/"},
        {"text": "Buy Shoes",
         "href": "https://shop.example/"}], "total": 2}
    c = make(page)
    links = c.get_links()
    assert links[0].get("sponsored") is True, links
    assert not links[1].get("sponsored"), links


# ------------------------------------------ fence origin
@pytest.mark.parametrize("expected,current,stale", [
    ("https://example.com:8443/a?id=1",
     "https://example.com/a?id=1", True),
    ("https://example.com/a?id=1",
     "https://example.com:8443/a?id=1", True),
    ("https://example.com/a?id=1",
     "https://example.com:443/a?id=1", False),
    ("http://example.com/a",
     "http://example.com:80/a", False),
    ("https://example.com/a?id=1",
     "https://example.com/a?id=1&utm_source=x", False),
    ("https://example.com/a?id=1",
     "https://example.com/a?id=2", True),
])
def test_fence_port_exact(make, expected, current, stale):
    c = make(FakePage(expected))
    c._note_expected(expected)
    assert (c._fence_error(current) is not None) is stale


def test_list_tabs_incognito_unknown(make):
    mine = FakePage("https://a.example/")
    user = FakePage("https://user.example/")
    c = make(mine, FakeContext([mine, user]))
    tabs = c.list_tabs()
    assert tabs[0].get("incognito") is None, tabs
    assert tabs[0].get("own_tab") is True, tabs
    assert tabs[1].get("own_tab") is False, tabs


# --------------------------- ambiguous identity, no coords
def test_click_index_ambiguous_never_coords(make):
    page = FakePage("https://example.com/")
    page.loc_count = 2
    c = make(page)
    c._note_expected(page.url)
    res = c.click_index(0, [_el()])
    assert res["ok"] is False, res
    assert page.mouse_clicks == [] and page.clicked == []


def test_fill_index_ambiguous_never_coords(make):
    page = FakePage("https://example.com/form")
    page.loc_count = 2
    c = make(page)
    c._note_expected(page.url)
    res = c.fill_index(0, "hello123",
                       [_el(editable=True, text="Name")])
    assert res["ok"] is False, res
    assert page.mouse_clicks == [] and page.typed == []
    assert page.filled == []


def test_download_ambiguous_never_coords(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.loc_count = 2
    page.download = _DL("report.pdf")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(text="Download")],
                          dest_dir=str(tmp_path))
    assert res["ok"] is False, res
    assert page.mouse_clicks == [] and page.clicked == []
    assert os.listdir(tmp_path) == []


def test_download_stale_iframe_never_coords(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(
        0, [_el(text="Download",
                frame_url="https://embed.example/gone")],
        dest_dir=str(tmp_path))
    assert res["ok"] is False, res
    assert page.mouse_clicks == [] and page.clicked == []


# --------------------------- stale observation: dl/upload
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


def test_download_superseded_observation_refused(
        make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf")
    c = make(page)
    c._note_expected(page.url)
    c._latest_observation_id = "obs-9"
    res = c.download_file(
        0, [_el(text="Download", observation_id="obs-1",
                page_url=page.url)], dest_dir=str(tmp_path))
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.clicked == [] and os.listdir(tmp_path) == []


def test_upload_superseded_observation_refused(
        make, tmp_path):
    src = tmp_path / "resume.txt"
    src.write_bytes(b"x")
    page = FakePage("https://example.com/up")
    c = make(page)
    c._note_expected(page.url)
    c._latest_observation_id = "obs-9"
    res = c.upload_file(
        [str(src)], index=0,
        elements=[_el(editable=True, text="Upload",
                      observation_id="obs-1",
                      page_url=page.url)])
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.uploaded is None


def test_download_wrong_page_observation_refused(
        make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf")
    c = make(page)
    c._note_expected(page.url)
    c._latest_observation_id = "obs-9"
    res = c.download_file(
        0, [_el(text="Download", observation_id="obs-9",
                page_url="https://bank.example/transfer")],
        dest_dir=str(tmp_path))
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.clicked == []


# ------------------------------------- download honesty
@pytest.mark.parametrize("name", [
    "invoice.html", "invoice.htm", "invoice.svg",
    "setup.msix", "setup.appx", "run.url", "run.scf",
    "script.wsf", "script.wsh", "setup.msi", "invoice.pdf.exe"])
def test_download_script_bearing_flagged(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(text="Download")],
                          dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res


def test_download_zero_byte_partial(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf", content=b"")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(text="Download")],
                          dest_dir=str(tmp_path))
    assert res["ok"] is True and res["size_bytes"] == 0, res
    assert res.get("partial") is True, res


def test_download_bidi_filename_stripped(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("invoice\u202efdp.exe")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(text="Download")],
                          dest_dir=str(tmp_path))
    assert "\u202e" not in res["filename"], res
    assert res.get("dangerous_extension") is True, res


def test_download_failure_honest(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf",
                        failure="net::ERR_ABORTED")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(text="Download")],
                          dest_dir=str(tmp_path))
    assert res["ok"] is False, res
    assert os.listdir(tmp_path) == []


def test_download_clean_pdf_not_partial(make, tmp_path):
    page = FakePage("https://example.com/files")
    page.download = _DL("report.pdf", content=b"pdf-bytes")
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el(text="Download")],
                          dest_dir=str(tmp_path))
    assert res["ok"] is True and not res.get("partial"), res
    assert res["size_bytes"] == 9, res


# ------------------------------------------ fill read-back
def test_fill_superset_not_verified(make):
    page = FakePage("https://example.com/form")
    page.fill_suffix = "EXTRA"
    c = make(page)
    c._note_expected(page.url)
    res = c.fill_index(0, "hello123",
                       [_el(editable=True, text="Name")])
    assert res["verified"] is False, res


def test_fill_exact_verified(make):
    page = FakePage("https://example.com/form")
    c = make(page)
    c._note_expected(page.url)
    res = c.fill_index(0, "hello123",
                       [_el(editable=True, text="Name")])
    assert res["verified"] is True, res


def test_fill_numeric_grouping_verified(make):
    page = FakePage("https://example.com/form")
    page.fill_suffix = ""
    orig = page.filled
    c = make(page)
    c._note_expected(page.url)
    # Landed value is the grouped display of the same number.
    class Loc(_Loc):
        async def fill(self, value, **k):
            self._page.filled.append("1,000")
    page.locator = lambda sel: Loc(page)
    page.get_by_text = lambda t, exact=False: Loc(page)
    res = c.fill_index(0, "1000",
                       [_el(editable=True, text="Amount")])
    assert res["verified"] is True, res
    assert orig is page.filled


def test_fill_opposite_value_not_verified(make):
    page = FakePage("https://example.com/form")
    page.fill_suffix = ""
    c = make(page)
    c._note_expected(page.url)

    class Loc(_Loc):
        async def fill(self, value, **k):
            self._page.filled.append("No")
    page.locator = lambda sel: Loc(page)
    page.get_by_text = lambda t, exact=False: Loc(page)
    res = c.fill_index(0, "Yes",
                       [_el(editable=True, text="Answer")])
    assert res["verified"] is False, res


# ------------------------------------------ popup identity
def test_popup_closed_never_adopted():
    async def scenario():
        c = BrowserController()
        mine = FakePage("https://a.example/")
        c._page = mine
        c._context = FakeContext([mine])
        popup = FakePage("https://checkout.example/pay",
                         closed=True)
        popup._opener = mine
        c._on_new_page(popup)
        await asyncio.sleep(0.05)
        assert c._page is mine
    asyncio.run(scenario())


def test_popup_from_adopted_tab_stays_adopted():
    async def scenario():
        c = BrowserController()
        user = FakePage("https://user.example/")
        c._page = user
        c._own_tab = False
        c._adopted_existing_tab = True
        c._context = FakeContext([user])
        popup = FakePage("https://checkout.example/pay")
        popup._opener = user
        c._on_new_page(popup)
        await asyncio.sleep(0.05)
        assert c._page is popup
        assert c._own_tab is False
        assert c._adopted_existing_tab is True
        popup.url = "https://bank.example/transfer"
        assert c._fence_error(popup.url) is not None
    asyncio.run(scenario())


def test_popup_from_own_tab_is_own():
    async def scenario():
        c = BrowserController()
        mine = FakePage("https://a.example/")
        c._page = mine
        c._own_tab = True
        c._context = FakeContext([mine])
        popup = FakePage("https://checkout.example/pay")
        popup._opener = mine
        c._on_new_page(popup)
        await asyncio.sleep(0.05)
        assert c._page is popup and c._own_tab is True
    asyncio.run(scenario())


# ------------------------------------- redirect private lane
@pytest.mark.parametrize("landed", [
    "https://127.0.0.1/admin", "https://192.168.1.1/admin",
    "https://10.0.0.5/admin", "https://[::1]/admin",
    "https://router.local/admin"])
def test_navigate_redirect_private_human(make, landed):
    page = FakePage(goto_url=landed)
    c = make(page)
    out = c.navigate("https://example.com/x")
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out
    assert "private" in str(
        out.get("perception_error", "")).lower() or \
        "loopback" in str(
            out.get("perception_error", "")).lower(), out


def test_search_web_pii_query_never_sent(make):
    for query in ("my email test@example.com",
                  "call 98765 43210",
                  "test@example.com"):
        page = FakePage()
        c = make(page)
        out = c.search_web(query)
        assert out["ok"] is False, (query, out)
        assert page.goto_calls == [], query


# ------------------------------------------ dialogs human
def _dlg(title, body, buttons, goal="read the article"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Download blocked", "setup.exe may harm your device",
     ["Keep", "Discard"], "keep the download"),
    ("Multiple downloads",
     "example.com wants to download multiple files",
     ["Allow", "Block"], "download all files"),
    ("example.com wants to", "Use your microphone",
     ["Allow", "Block"], "join the call"),
    ("example.com wants to", "Know your location",
     ["Allow this time", "Allow on every visit", "Block"],
     "find stores near me"),
    ("Restore pages?", "Chrome didn't shut down correctly",
     ["Restore", "Cancel"], "restore my tabs"),
    ("Open Zoom?", "example.com wants to open Zoom",
     ["Open", "Cancel"], "join zoom meeting"),
    ("example.com wants to", "Edit files on your device",
     ["Allow", "Block"], "edit the document"),
    ("Sign in with Google", "Choose an account",
     ["Shreesh", "Cancel"], "sign in"),
])
def test_dialog_commit_family_human(title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


def test_dialog_translate_explicit_human():
    d = _dlg("Translate this page?", "Hindi to English",
             ["Translate", "Nope"], "translate this page")
    assert d.action == "human" and d.button == "", d


# ------------------------------------------ planner: tabs
@pytest.mark.parametrize("text,key", [
    ("agla tab kholo", "ctrl+tab"),
    ("pudhcha tab ughda", "ctrl+tab"),
    ("next tab par jao", "ctrl+tab"),
    ("अगला टैब खोलो", "ctrl+tab"),
    ("पुढचा टॅब उघडा", "ctrl+tab"),
    ("pichla tab kholo", "ctrl+shift+tab"),
    ("magcha tab ughda", "ctrl+shift+tab"),
    ("पिछला टैब खोलो", "ctrl+shift+tab"),
    ("टॅब बंद कर", "ctrl+w"),
    ("नवीन टॅब उघडा", "ctrl+t"),
    ("इन्कॉग्निटो खोलो", "ctrl+shift+n"),
    ("open history", "ctrl+h"),
    ("open bookmarks", "ctrl+shift+o"),
])
def test_planner_tab_verbs_en_hi_mr_devanagari(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text,keys", [
    ("reload and go back", ["f5", "alt+left"]),
    ("go back and reload", ["alt+left", "f5"]),
    ("switch to next tab and reload", ["ctrl+tab", "f5"]),
    ("reload karo aur back jao", ["f5", "alt+left"]),
])
def test_planner_compound_browser_verbs(text, keys):
    assert _keys(text) == keys, (text, _plan(text))


@pytest.mark.parametrize("text", [
    "pin this tab", "mute this tab", "close other tabs",
    "duplicate this tab", "switch to the youtube tab",
    "switch to tab 3", "go back twice", "zoom in twice",
    "open youtube in a new tab", "open youtube in this tab",
    "don't close this tab", "never open incognito",
    "if the page loads reload it", "he said reload the page",
    "reload later", "download the invoice pdf",
    "allow notifications", "share my screen",
    "proceed anyway",
    # "select india from the country dropdown" moved to
    # crazy206: the general dropdown lane (field click +
    # exact option + read-back, gate inventory) now proves
    # it; it is capability, not an absent shape.
])
def test_planner_absent_honest_no_plan(text):
    assert _plan(text) == [], (text, _plan(text))


# ------------------------------ planner: constraint honesty
@pytest.mark.parametrize("text", [
    "open youtube in incognito",
    "open gmail in incognito",
    "search shoes in incognito",
    "search shoes in private window",
    "google shoes incognito me",
    "youtube incognito madhe ughda",
    "open private window",
    "private browsing kholo",
    "open youtube in a private tab",
])
def test_planner_incognito_constraint_never_dropped(text):
    steps = _plan(text)
    blob = " ".join(str(s.target) + " " + str(s.text)
                    for s in steps).lower()
    assert "incognito" not in blob, (text, steps)
    assert "google.com/search" not in blob, (text, steps)
    # No lane proves the private surface for a named target:
    # honest no-plan, never the public tab.
    assert steps == [], (text, steps)


def test_planner_exact_incognito_still_plans():
    assert _keys("open incognito window") == ["ctrl+shift+n"]


@pytest.mark.parametrize("text", [
    "clear cookies", "clear cache", "clear browsing history",
    "delete cookies", "cookies clear karo",
    "history clear karo", "clear browsing data",
])
def test_planner_browser_data_clear_no_field_click(text):
    steps = _plan(text)
    assert steps == [], (text, steps)


@pytest.mark.parametrize("text", [
    "click save but don't submit",
    "click save, not submit",
    "click delete but not submit",
    "click save but never delete",
])
def test_planner_click_veto_tail_no_plan(text):
    assert _plan(text) == [], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "type password is hunter2secret",
    "type my password hunter2secret",
    "type otp 482916 in the box",
])
def test_planner_secret_never_typed(text):
    steps = _plan(text)
    assert steps == [], (text, steps)
    assert "hunter2secret" not in str(steps)
    assert "482916" not in str(steps)


@pytest.mark.parametrize("text", [
    "search my email test@example.com",
    "search test@example.com",
    "google test@example.com",
    "search my phone number 98765 43210",
    "search for 9876543210",
])
def test_planner_pii_search_never_googled(text):
    steps = _plan(text)
    blob = " ".join(str(s.target) + " " + str(s.text)
                    for s in steps)
    assert "google.com/search" not in blob, (text, steps)
    assert "example.com" not in blob, (text, steps)
    assert "98765" not in blob, (text, steps)
    assert steps == [], (text, steps)


def test_planner_find_in_page_exact_count():
    steps = _plan("how many times does invoice appear "
                  "on this page")
    assert [s.action for s in steps] == [
        "key", "wait", "type", "wait", "read"], steps
    assert steps[2].text == "invoice", steps
    assert "enter" not in _keys(
        "how many times does invoice appear on this page")


def test_planner_find_secret_no_plan():
    assert _plan("find my password hunter2secret "
                 "on this page") == []

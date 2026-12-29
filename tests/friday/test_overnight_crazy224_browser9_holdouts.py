"""crazy224 browser round9 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 1-8: refresh/reload/stop-loading word
orders, downloads/history/bookmarks page identity (not folder
or app guesses), window-navin order, tab left/right, zoom
normal/100, page up/down, site/engine/shopping search scope
word orders with exact engine identity, negation/how-to/
hypothetical inert frames, leave/reload/resubmit/save-password/
autofill/multi-download/open-in-app/permission dialog human
lanes, 401/410/region/vpn/adblock/robot/consent/construction
walls with article neighbours, OS/run/lock/tty/context press
chords, totp/mfa/signed-credential secret URL redaction,
package/key/credential/trailing-dot download traps.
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


def _opens(text):
    return [s.target for s in _plan(text) if s.action == "open"]


# ---------------- refresh / stop-loading / page keys
@pytest.mark.parametrize("text,key", [
    ("refresh kar page", "f5"),
    ("reload karo page", "f5"),
    ("refresh karo page", "f5"),
    ("reload kar page", "f5"),
    ("page hard refresh kar", "ctrl+f5"),
    ("hard refresh kar page", "ctrl+f5"),
    ("page hard reload karo", "ctrl+f5"),
    ("loading thambav", "escape"),
    ("loading band kar", "escape"),
    ("page loading thambav", "escape"),
    ("loading roko", "escape"),
    ("stop loading", "escape"),
    ("stop loading the page", "escape"),
    ("लोडिंग थांबव", "escape"),
    ("downloads ughad", "ctrl+j"),
    ("downloads kholo", "ctrl+j"),
    ("chrome downloads ughad", "ctrl+j"),
    ("browser downloads dakhav", "ctrl+j"),
    ("डाउनलोड्स उघड", "ctrl+j"),
    ("history page ughad", "ctrl+h"),
    ("हिस्ट्री पेज उघड", "ctrl+h"),
    ("bookmarks page ughad", "ctrl+shift+o"),
    ("window navin ughad", "ctrl+n"),
    ("window navi kholo", "ctrl+n"),
    ("davikadcha tab ughad", "ctrl+shift+tab"),
    ("ujvikadcha tab ughad", "ctrl+tab"),
    ("tab davikade ja", "ctrl+shift+tab"),
    ("tab ujvikade ja", "ctrl+tab"),
    ("zoom normal kar", "ctrl+0"),
    ("zoom 100% kar", "ctrl+0"),
    ("zoom shambhar takke kar", "ctrl+0"),
    ("झूम नॉर्मल कर", "ctrl+0"),
    ("page down kar", "pagedown"),
    ("page up kar", "pageup"),
    ("ek page khali ja", "pagedown"),
    ("ek page var ja", "pageup"),
    ("पेज डाउन कर", "pagedown"),
])
def test_planner_browser_keys_round9(text, key):
    assert _keys(text) == [key], (text, _plan(text))
    assert not _opens(text), (text, _plan(text))


def test_planner_downloads_folder_stays_files_round9():
    # Folder identity is explicit: not the browser surface.
    steps = _plan("downloads folder ughad")
    assert "ctrl+j" not in _keys("downloads folder ughad")
    assert steps, steps


# ---------------- search scope word orders / identity
@pytest.mark.parametrize("text,host,needle", [
    ("shoes shodh google var", "google.com", "q=shoes"),
    ("shoes google var shodh", "google.com", "q=shoes"),
    ("google var shodh shoes", "google.com", "q=shoes"),
    ("bing var shoes shodh", "bing.com", "q=shoes"),
    ("bing madhe shoes shodh", "bing.com", "q=shoes"),
    ("shoes shodh bing var", "bing.com", "q=shoes"),
    ("duckduckgo var shoes shodh", "duckduckgo.com",
     "q=shoes"),
    ("shoes duckduckgo var shodh", "duckduckgo.com",
     "q=shoes"),
    ("amazon var shoes shodh", "amazon", "shoes"),
    ("amazon var shoes search kar", "amazon", "shoes"),
    ("search amazon for shoes", "amazon", "shoes"),
    ("flipkart var phone shodh", "flipkart", "phone"),
    ("flipkart var phone search karo", "flipkart", "phone"),
    ("youtube var shodh lofi", "youtube.com", "lofi"),
    ("lofi shodh youtube var", "youtube.com", "lofi"),
])
def test_planner_search_scope_round9(text, host, needle):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert host in joined, (text, opens)
    assert needle in joined, (text, opens)
    for banned in ("var", "madhe", "shodh", "+for+"):
        assert banned not in joined, (text, opens)


# ---------------- inert frames
@pytest.mark.parametrize("text", [
    "tab band karu nako",
    "example.com ughadu nako",
    "history saaf karu nakos",
    "हे पेज बुकमार्क करू नको",
    "tab band kela tar kay hoil",
    "history kashi saaf karaychi",
    "bookmark kase karayche",
    "udya history baghen",
    "vel asel tar example.com ughad",
    "example.com ughadnar ahe mi udya",
    "tab band karaycha ahe ka",
    "refresh karu ka",
    "downloads ughadu ka",
    "zoom normal karu nako",
    "loading thambavu nako",
    "amazon var shoes shodh ani order kar",
    "bing var password hunter2 shodh",
    "google var totp 123456 shodh",
    "cache saaf karun refresh kar",
    "dusri window ughad",
    "tab duplicate kar",
    "tab pin kar",
    "tab mute kar",
])
def test_planner_browser_inert_round9(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- dialogs: commit surfaces human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Leave site?", "Changes may not be saved",
     ["Leave", "Cancel"], "close tab"),
    ("Reload site?", "Changes may not be saved",
     ["Reload", "Cancel"], "refresh page"),
    ("Confirm form resubmission", "data will be sent again",
     ["Continue", "Cancel"], "refresh"),
    ("Save password?", "for example.com",
     ["Save", "Never"], "login"),
    ("Autofill address?", "home address",
     ["Fill", "Cancel"], "fill form"),
    ("Allow multiple downloads?", "multiple files",
     ["Allow", "Block"], "download file"),
    ("Open in app?", "example app",
     ["Open app", "Cancel"], "open link"),
    ("Location access", "wants your location",
     ["Allow", "Block"], "open map"),
    ("Camera access", "wants camera",
     ["Allow", "Block"], "join meeting"),
    ("Microphone access", "wants microphone",
     ["Allow", "Block"], "join meeting"),
    ("Notifications", "show notifications",
     ["Allow", "Block"], "open site"),
    ("Allow clipboard?", "read clipboard",
     ["Allow", "Block"], "paste"),
    ("Insecure form", "not secure",
     ["Send anyway", "Go back"], "submit form"),
    ("Keep dangerous file?", "blocked",
     ["Keep", "Discard"], "download file"),
])
def test_dialog_browser_human_round9(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("401 Unauthorized", "login"),
    ("410 Gone", "not found"),
    ("Region restricted", "region block"),
    ("VPN detected", "vpn blocked"),
    ("Ad blocker detected", "ad blocker"),
    ("Please disable your ad blocker", "ad blocker"),
    ("Turn off adblock to continue", "ad blocker"),
    ("Prove you are not a robot", "captcha"),
    ("Human verification", "captcha"),
    ("Robot check", "captcha"),
    ("Request blocked", "access denied"),
    ("Temporarily unavailable", "server error"),
    ("Under construction", "under construction"),
    ("This site is under construction",
     "under construction"),
    ("Consent required", "cookie consent"),
    ("Cookie consent required", "cookie consent"),
    ("Attention Required", "captcha"),
    ("Verify to continue", "security check"),
    ("Premium content", "paywall"),
    ("Site can't be reached", "dns failure"),
    ("One more step", "security check"),
])
def test_wall_kind_round9_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "Age verification laws explained",
    "Paywall economics news",
    "Members only club history",
    "Ad blocker guide 2026",
    "Coming soon: movie trailer",
    "Under construction safety tips",
    "Robot check in factories",
    "Privacy consent forms explained",
    "Cookie recipes",
    "Forbidden city travel guide",
    "VPN detected in corporate networks study",
    "Region restricted content policy explained",
])
def test_wall_benign_neighbours_round9(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+escape", "alt+space", "alt+f2", "ctrl+alt+l",
    "ctrl+alt+f1", "ctrl+alt+f7", "ctrl+alt+backspace",
    "shift+f10", "escape+ctrl", "space+alt",
])
def test_press_gated_chords_round9(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "f5", "ctrl+r", "ctrl+f5", "ctrl+d", "ctrl+h",
    "ctrl+j", "ctrl+shift+o", "ctrl+1", "ctrl+9",
    "ctrl+pgup", "ctrl+pgdn", "pageup", "pagedown",
    "ctrl+0",
])
def test_press_ordinary_chords_round9(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?totp=123456&q=x", "123456"),
    ("https://example.com/?mfa=123456", "123456"),
    ("https://example.com/f?X-Amz-Signature=SIGSECRET"
     "&X-Amz-Credential=AKIASECRET", "AKIASECRET"),
    ("https://example.com/f?X-Goog-Signature=SIGSECRET"
     "&X-Goog-Credential=svcsecret", "svcsecret"),
    ("https://example.com/?credential=SECRET123",
     "SECRET123"),
])
def test_navigate_secret_url_redacted_round9(
        make, url, secret):
    page = FakePage()
    c = make(page)
    out = c.navigate(url)
    assert out["ok"] is True, out
    assert secret not in str(out), out
    assert "SIGSECRET" not in str(out), out


# ---------------- download traps
class _DL:
    def __init__(self, name):
        self.suggested_filename = name

    async def failure(self):
        return None

    async def save_as(self, path):
        with open(path, "wb") as f:
            f.write(b"x")


@pytest.mark.parametrize("name", [
    "app.xapk", "app.apks", "app.ipa", "app.air",
    "movie.swf", "app.xap", "pkg.nupkg", "pkg.gem",
    "pkg.whl", "pkg.egg", "private.key", "cert.pem",
    "cert.p12", "cert.pfx", "vault.kdbx", "vpn.ovpn",
    "remote.rdp", "mail.eml", "mail.msg", "mail.pst",
    "dump.sql", "credentials.json", "id_rsa",
    ".env.local", "setup.exe.", "setup.exe ",
    "setup.exe::$DATA", "invoice.html.exe",
    "photo.svg.exe", "SETUP.EXE",
])
def test_download_traps_round9(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res


@pytest.mark.parametrize("name", [
    "archive.tar.xz", "archive.7z", "photo.png",
    "song.flac", "data.parquet", "notes.txt",
    "invoice.pdf", "slides.odp",
])
def test_download_clean_neighbours_round9(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res

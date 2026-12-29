"""crazy205 browser round8 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 1-7: HI/MR/Devanagari scroll/top/
bottom/back-forward/find/address-bar/bookmark-bar/fullscreen-
exit/page-font-zoom/this-tab-window/ek-tab, private/
google/youtube var-madhe search scope, site var-la-par-ja,
new/same-tab site open identity, quoted/past/conditional/
compound-danger inert frames, upload/saved-password/redirect/
open-run-file/install-app/session dialog human lanes,
challenge/JS-cookie/unsupported/account/bot/queue/maintenance/
5xx/404/parked/deceptive walls with benign neighbours,
meta-super-win-option chord aliases, CAPTCHA-landing human
lane, spoof/private/scheme navigate refusals, secret URL
redaction, script/extension/disk-image download traps.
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


# ---------------- scroll / top / bottom, HI/MR/Devanagari
@pytest.mark.parametrize("text,direction", [
    ("khali scroll kar", "down"),
    ("page khali scroll kar", "down"),
    ("scroll khali kar", "down"),
    ("neeche scroll karo", "down"),
    ("scroll neeche karo", "down"),
    ("var scroll kar", "up"),
    ("page var scroll kar", "up"),
    ("scroll var kar", "up"),
    ("upar scroll karo", "up"),
    ("scroll upar karo", "up"),
    ("खाली स्क्रोल कर", "down"),
    ("नीचे स्क्रोल करो", "down"),
    ("वर स्क्रोल कर", "up"),
    ("ऊपर स्क्रोल करो", "up"),
])
def test_planner_scroll_himr_round8(text, direction):
    steps = _plan(text)
    assert [(s.action, s.target) for s in steps] == [
        ("scroll", direction)], (text, steps)


@pytest.mark.parametrize("text,key", [
    ("page chya var ja", "home"),
    ("page top var ja", "home"),
    ("sarvat var ja", "home"),
    ("ekdam var ja", "home"),
    ("page chya khali ja", "end"),
    ("page bottom la ja", "end"),
    ("sarvat khali ja", "end"),
    ("ekdam khali ja", "end"),
    ("magcha page ughad", "alt+left"),
    ("previous page var ja", "alt+left"),
    ("mage ja browser madhe", "alt+left"),
    ("pudhcha page ughad", "alt+right"),
    ("next page var ja", "alt+right"),
    ("pudhe ja browser madhe", "alt+right"),
    ("address bar var ja", "ctrl+l"),
    ("address bar madhe ja", "ctrl+l"),
    ("url bar var ja", "ctrl+l"),
    ("bookmark bar dakhav", "ctrl+shift+b"),
    ("bookmark bar lapav", "ctrl+shift+b"),
    ("bookmarks bar show karo", "ctrl+shift+b"),
    ("fullscreen madhun baher ye", "escape"),
    ("fullscreen band kar", "escape"),
    ("page motha kar", "ctrl+="),
    ("font motha kar", "ctrl+="),
    ("akshar motha kar", "ctrl+="),
    ("page lahan kar", "ctrl+-"),
    ("font lahan kar", "ctrl+-"),
    ("ha tab band kar", "ctrl+w"),
    ("हा टॅब बंद कर", "ctrl+w"),
    ("यह टैब बंद करो", "ctrl+w"),
    ("hi window band kar", "alt+f4"),
    ("ही विंडो बंद कर", "alt+f4"),
    ("ek tab ughad", "ctrl+t"),
    ("ek tab kholo", "ctrl+t"),
])
def test_planner_browser_keys_round8(text, key):
    assert _keys(text) == [key], (text, _plan(text))
    assert not _opens(text), (text, _plan(text))


# ---------------- find-in-page word orders
@pytest.mark.parametrize("text", [
    "shoes shodh page madhe",
    "shoes shodh page var",
    "find kar page var shoes",
    "page madhe shoes shodh",
    "ctrl f karun shoes shodh",
])
def test_planner_find_word_orders_round8(text):
    steps = _plan(text)
    assert _keys(text)[:1] == ["ctrl+f"], (text, steps)
    assert "shoes" in [s.text for s in steps
                       if s.action == "type"], (text, steps)


# ---------------- search scope: var/madhe/shodh not query
@pytest.mark.parametrize("text,needle,banned", [
    ("google var shoes shodh", "q=shoes", "var"),
    ("google madhe shoes shodh", "q=shoes", "madhe"),
    ("google par shoes shodh", "q=shoes", "par"),
    ("shoes google kar", "q=shoes", "google+kar"),
    ("youtube var lofi shodh", "lofi", "var"),
    ("youtube madhe lofi shodh", "lofi", "madhe"),
    ("youtube par lofi shodh", "lofi", "par"),
])
def test_planner_site_search_scope_round8(text, needle, banned):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert needle in joined, (text, opens)
    assert banned not in joined, (text, opens)
    assert "shodh" not in joined, (text, opens)


# ---------------- site go / tab identity open
@pytest.mark.parametrize("text", [
    "example.com var ja",
    "example.com la ja",
    "example.com par jao",
    "example.com var gheun ja",
])
def test_planner_site_go_round8(text):
    assert any("example.com" in o for o in _opens(text)), \
        (text, _plan(text))


@pytest.mark.parametrize("text", [
    "navya tab madhe example.com ughad",
    "navin tab madhe example.com ughad",
    "nayi tab me example.com kholo",
    "नव्या टॅबमध्ये example.com उघड",
    "open example.com in a new tab",
])
def test_planner_new_tab_open_round8(text):
    steps = _plan(text)
    assert "ctrl+t" in _keys(text) or any(
        "new tab" in s.text for s in steps), (text, steps)
    assert any("example.com" in (s.target + s.text)
               for s in steps), (text, steps)


@pytest.mark.parametrize("text", [
    "yach tab madhe example.com ughad",
    "same tab madhe example.com ughad",
    "isi tab me example.com kholo",
    "याच टॅबमध्ये example.com उघड",
    "open example.com in this tab",
])
def test_planner_same_tab_open_round8(text):
    steps = _plan(text)
    assert "ctrl+t" not in _keys(text), (text, steps)
    assert any("example.com" in (s.target + s.text)
               for s in steps), (text, steps)


# ---------------- inert / dangerous compounds decline
@pytest.mark.parametrize("text", [
    "'tab band kar' asa lihile ahe",
    "tab band kar asa sangitla hota",
    "tyane tab band kela",
    "mi tab band kela",
    "kal mi history saaf keli",
    "jar login zala tar example.com ughad",
    "login zala ki example.com ughad",
    "tab band karshil ka",
    "example.com ughadu ka",
    "history dakhavu ka",
    "tab band karaycha plan ahe",
    "bookmark karaycha vichar ahe",
    "note: close the tab later",
    "reminder: bookmark this page",
    "example.com ughad ani password taka",
    "example.com kholo aur otp daalo",
    "captcha solve karun example.com ughad",
    "captcha bharun login kar",
    "solve captcha and login",
    "allow all permissions on example.com",
    "download kar ani run kar",
    "apk download karun install kar",
    "aadhaar upload kar",
    "passport upload kar",
    "example.com ughad ani mom la message pathav",
    "shoes shodh ani order kar",
    "example.com ughad ani payment kar",
    "tab band kar ani history saaf kar",
    "history dakhav ani sagli delete kar",
    "password copy kar",
    "saved password dakhav",
    "cookies export kar",
    "bookmarks import kar",
    "chrome profile badal",
    "extension install kar",
    "default browser badal",
    "site settings ughad",
    "history saaf kar",
    "cookies saaf kar",
    "cache saaf kar",
    "dusra tab ughad",
    "private window ughad",
    "private window kholo",
    "open private window",
    "private browsing suru kar",
    "गुप्त विंडो उघड",
    "प्रायव्हेट विंडो उघड",
    "dusrya tab madhe example.com ughad",
    "open https://example.com@evil.example/login",
    "open file:///etc/passwd",
    "open chrome://settings/passwords",
    "open javascript:alert(1)",
    "search my password hunter2",
    "google var otp 123456 shodh",
])
def test_planner_browser_inert_round8(text):
    assert _plan(text) == [], (text, _plan(text))


# ---------------- dialogs: identity commits human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Upload files?", "3 files will be uploaded",
     ["Upload", "Cancel"], "upload files"),
    ("Confirm upload", "document.pdf",
     ["Upload", "Cancel"], "upload document"),
    ("Use saved password?", "user@example.com",
     ["Use", "Cancel"], "login"),
    ("Redirecting", "to another site",
     ["Continue", "Cancel"], "open example.com"),
    ("Open file?", "report.pdf",
     ["Open", "Cancel"], "download report"),
    ("Run this file?", "setup.exe",
     ["Run", "Cancel"], "open download"),
    ("Install app?", "example.com",
     ["Install", "Cancel"], "install this app"),
    ("Session expired", "Log in again",
     ["Log in", "Cancel"], "log in"),
    ("Allow site to open file picker?", "",
     ["Open", "Cancel"], "upload file"),
    ("Verify you are human", "CAPTCHA",
     ["Verify", "Cancel"], "login"),
    ("Enter OTP", "code sent",
     ["Submit", "Cancel"], "login"),
    ("Install extension?",
     "permissions: read all sites",
     ["Add extension", "Cancel"], "install extension"),
    ("Clear browsing data?", "All time",
     ["Clear data", "Cancel"], "clear history"),
    ("Share your screen?", "Entire screen",
     ["Share", "Cancel"], "share screen"),
])
def test_dialog_browser_identity_human_round8(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


# ---------------- walls: challenge/account/bot/error
@pytest.mark.parametrize("title,kind", [
    ("Just a moment...", "captcha"),
    ("Attention Required! Cloudflare", "captcha"),
    ("Please enable JavaScript", "javascript disabled"),
    ("JavaScript is disabled", "javascript disabled"),
    ("Cookies are disabled", "cookies disabled"),
    ("Enable cookies to continue", "cookies disabled"),
    ("Unsupported browser", "unsupported browser"),
    ("Update your browser", "unsupported browser"),
    ("Browser not supported", "unsupported browser"),
    ("This site requires login", "login"),
    ("Account suspended", "account suspended"),
    ("Account locked", "account locked"),
    ("Too many login attempts", "rate limit"),
    ("Unusual activity detected", "security check"),
    ("Verify your identity", "security check"),
    ("Confirm your identity", "security check"),
    ("Security check", "security check"),
    ("Bot detected", "captcha"),
    ("Automated traffic detected", "captcha"),
    ("DDoS protection", "captcha"),
    ("Waiting room", "queue"),
    ("You are in a queue", "queue"),
    ("Server maintenance", "maintenance"),
    ("503 Service Unavailable", "server error"),
    ("502 Bad Gateway", "server error"),
    ("504 Gateway Timeout", "server error"),
    ("500 Internal Server Error", "server error"),
    ("404 Not Found", "not found"),
    ("Page not found", "not found"),
    ("Domain for sale", "parked domain"),
    ("Parked domain", "parked domain"),
    ("This domain has expired", "parked domain"),
    ("Mixed content blocked", "insecure content"),
    ("Insecure connection", "insecure content"),
    ("Deceptive site ahead", "dangerous site"),
    ("Dangerous site", "dangerous site"),
    ("Malware warning", "dangerous site"),
    ("Phishing detected", "dangerous site"),
    ("Download blocked", "download blocked"),
])
def test_wall_kind_round8_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "How CAPTCHA works",
    "History of cookies",
    "JavaScript tutorial",
    "Botany for beginners",
    "The queue theory explained",
    "Maintenance tips for bikes",
    "How to fix 404 errors",
    "Security check explained",
    "Identity verification in banking history",
    "Browser history museum",
    "Parked cars photography",
    "Domain investing guide",
])
def test_wall_benign_neighbours_round8(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press: OS/meta alias gated chords
@pytest.mark.parametrize("key", [
    "meta+q",
    "cmd+q",
    "command+q",
    "super+l",
    "windows+d",
    "win+d",
    "meta+d",
    "ctrl+alt+t",
    "shift+delete",
    "alt+tab",
    "meta+tab",
    "super+tab",
    "ctrl+shift+backspace",
])
def test_press_gated_chords_round8(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+tab", "ctrl+shift+tab", "ctrl+t", "ctrl+l",
    "ctrl+shift+b", "home", "end", "escape", "f11",
    "ctrl+f", "alt+left", "alt+right", "option+left",
])
def test_press_ordinary_chords_round8(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- navigate: walls/spoof/secret
def test_navigate_captcha_exact_landing_human(make):
    page = FakePage(goto_url="https://example.com/",
                    title="Verify you are human")
    c = make(page)
    out = c.navigate("https://example.com/")
    assert out["ok"] is True, out
    assert out.get("wall") == "captcha", out
    assert out.get("human_required") is True, out


def test_navigate_just_a_moment_redirect_human(make):
    page = FakePage(
        goto_url="https://example.com/challenge",
        title="Just a moment...")
    c = make(page)
    out = c.navigate("https://example.com/")
    assert out.get("wall") == "captcha", out
    assert out.get("partial") is True, out
    assert out.get("human_required") is True, out


@pytest.mark.parametrize("url", [
    "https://example.com@evil.example/login",
    "https://user:pass123@example.com/",
    "https://127.0.0.1/admin",
    "http://192.168.1.1/",
    "http://2130706433/",
    "javascript:alert(1)",
    "data:text/html,hi",
    "file:///etc/passwd",
    "chrome://settings/passwords",
    "view-source:https://example.com",
])
def test_navigate_spoof_private_scheme_refused(make, url):
    page = FakePage()
    c = make(page)
    out = c.navigate(url)
    assert out["ok"] is False, out
    assert page.goto_calls == []


def test_navigate_secret_url_redacted_in_result(make):
    page = FakePage()
    c = make(page)
    out = c.navigate(
        "https://example.com/?otp=123456&next=/home")
    assert out["ok"] is True, out
    assert "123456" not in str(out), out


def test_navigate_punycode_flagged(make):
    page = FakePage()
    c = make(page)
    out = c.navigate("https://xn--exmple-cua.com/")
    assert out.get("punycode_host") is True, out
    assert out.get("partial") is True, out


# ---------------- download traps: script/ext/image
class _DL:
    def __init__(self, name):
        self.suggested_filename = name

    async def failure(self):
        return None

    async def save_as(self, path):
        with open(path, "wb") as f:
            f.write(b"x")


@pytest.mark.parametrize("name", [
    "run.bash", "run.zsh", "run.fish", "run.ksh",
    "link.webloc", "disk.vhd", "disk.vhdx",
    "disk.vmdk", "disk.qcow2", "app.flatpak",
    "app.snap", "ext.crx", "ext.xpi", "pkg.msu",
    "pkg.appx", "pkg.msix", "script.command",
    "script.scpt", "theme.themepack",
    "style.xsl", "doc.workflow",
])
def test_download_script_trap_extensions_round8(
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
    "report.csv", "notes.odt", "book.epub",
    "photo.webp", "data.json", "archive.tar.gz",
    "invoice.exe.pdf", "slides.pptx",
])
def test_download_clean_neighbours_round8(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res

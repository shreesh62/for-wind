"""crazy259 browser round11 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 1-10 (205/224/241): new named-site/
engine search scope EN/HI/MR/Devanagari with khojo/dhundho
verbs (never silent Google, scope words never query), tab/
window identity opens for named sites, browser-container
identity for safari/opera/vivaldi/arc/generic-browser/var
and Devanagari chrome (never a fake app named the sentence),
search-box/lens/image-search identity declines, chrome
flags/about/task-manager/reading surfaces decline, account/
passkey/security-key/autofill/multiple-download/fullscreen/
pointer-lock/restore/profile dialog human lanes with
save-card/install/sync/default step-back neighbours,
402/408/413/423/426/451/coming-soon/waitlist/invite/age/
suspended/2FA walls with article neighbours, menu/profile/
app-switch/terminal-variant press chords with hard-reload/
f6/pageup ordinary neighbours, mnemonic/swift/routing/
wallet/home-address/maiden/security-answer/blood/diagnosis/
geo secret URL keys, and appinstaller/notebook/script/
shell-rc/credential-file download traps with archive/font/
media/model/public-key clean neighbours.
"""
from __future__ import annotations

import re
import threading

import pytest

from friday.actions.browser_controller import (
    BrowserController, _redact_url, _wall_kind)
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


# ---------------- search scope: new sites/engines/verbs
@pytest.mark.parametrize("text,host,needle", [
    ("yahoo var shoes shodh", "yahoo.com", "shoes"),
    ("shoes yahoo var shodh", "yahoo.com", "shoes"),
    ("mojeek var shoes shodh", "mojeek.com", "shoes"),
    ("quora var shoes shodh", "quora.com", "shoes"),
    ("medium var shoes shodh", "medium.com", "shoes"),
    ("linkedin var rahul shodh", "linkedin.com", "rahul"),
    ("pinterest var shoes shodh", "pinterest.com", "shoes"),
    ("myntra var shoes shodh", "myntra.com", "shoes"),
    ("shoes myntra var shodh", "myntra.com", "shoes"),
    ("ajio var shoes shodh", "ajio.com", "shoes"),
    ("meesho var shoes shodh", "meesho.com", "shoes"),
    ("ebay var shoes shodh", "ebay.com", "shoes"),
    ("etsy var shoes shodh", "etsy.com", "shoes"),
    ("zomato var pizza shodh", "zomato.com", "pizza"),
    ("swiggy var pizza shodh", "swiggy.com", "pizza"),
    ("blinkit var milk shodh", "blinkit.com", "milk"),
    ("zepto var milk shodh", "zepto", "milk"),
    ("airbnb var goa shodh", "airbnb.com", "goa"),
    ("booking var goa shodh", "booking.com", "goa"),
    ("netflix var movie shodh", "netflix.com", "movie"),
    ("spotify var lofi shodh", "spotify.com", "lofi"),
    ("github madhe jarvis shodh", "github.com", "jarvis"),
    # Hindi khojo/dhundho verbs keep the named scope.
    ("amazon par shoes khojo", "amazon", "shoes"),
    ("flipkart par shoes khojo", "flipkart.com", "shoes"),
    ("amazon par shoes dhundho", "amazon", "shoes"),
    ("youtube var lofi khojo", "youtube.com", "lofi"),
    ("yahoo par shoes khojo", "yahoo.com", "shoes"),
    ("shoes khojo amazon par", "amazon", "shoes"),
    # English site-for / on-site shapes, never silent Google.
    ("search quora for shoes", "quora.com", "shoes"),
    ("search shoes on quora", "quora.com", "shoes"),
    ("search myntra for shoes", "myntra.com", "shoes"),
    ("search shoes on myntra", "myntra.com", "shoes"),
    # Devanagari site + scope + verb identity.
    ("अमेझॉन वर shoes शोध", "amazon", "shoes"),
    ("फ्लिपकार्ट वर shoes शोध", "flipkart.com", "shoes"),
    ("याहू वर shoes शोध", "yahoo.com", "shoes"),
])
def test_planner_search_scope_round11(text, host, needle):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert host in joined, (text, opens)
    assert needle in joined, (text, opens)
    assert "google.com/search" not in joined, (text, opens)
    for banned in ("var+", "madhe+", "shodh", "khojo",
                   "dhundho", "par+"):
        assert banned not in joined, (text, opens)


# ---------------- tab/window identity for named sites
@pytest.mark.parametrize("text,needle,key", [
    ("navya tab madhe youtube ughad", "youtube.com", "ctrl+t"),
    ("navin tab madhe youtube ughad", "youtube.com", "ctrl+t"),
    ("नवीन टॅब मध्ये youtube उघड", "youtube.com", "ctrl+t"),
    ("yach tab madhe youtube ughad", "youtube.com", None),
    ("same tab madhe gmail ughad", "mail.google", None),
    ("याच टॅब मध्ये youtube उघड", "youtube.com", None),
    ("navin window madhe gmail ughad", "mail.google", "ctrl+n"),
    ("new window madhe youtube ughad", "youtube.com", "ctrl+n"),
])
def test_planner_tab_window_site_round11(text, needle, key):
    steps = _plan(text)
    opens = _opens(text)
    assert opens and needle in " ".join(opens), (text, steps)
    if key:
        assert _keys(text) == [key], (text, steps)
    else:
        assert not _keys(text), (text, steps)


# ---------------- browser container identity
@pytest.mark.parametrize("text,app,needle", [
    ("firefox madhe example.com ughad", "firefox",
     "example.com"),
    ("microsoft edge madhe example.com ughad", "edge",
     "example.com"),
    ("brave browser madhe example.com ughad", "brave",
     "example.com"),
    ("chrome var example.com ughad", "chrome", "example.com"),
    ("firefox var example.com ughad", "firefox",
     "example.com"),
    ("edge var example.com ughad", "edge", "example.com"),
    ("क्रोम मध्ये youtube उघड", "chrome", "youtube.com"),
    ("क्रोम मध्ये example.com उघड", "chrome", "example.com"),
])
def test_planner_browser_container_round11(text, app, needle):
    steps = _plan(text)
    assert steps, (text, steps)
    assert steps[0].action == "open", (text, steps)
    assert steps[0].target == app, (text, steps)
    assert needle in (steps[0].text or ""), (text, steps)


@pytest.mark.parametrize("text", [
    # Unknown/generic browser identity is never a fake app
    # named the whole sentence.
    "safari madhe example.com ughad",
    "opera madhe example.com ughad",
    "vivaldi madhe example.com ughad",
    "arc madhe example.com ughad",
    "browser madhe youtube ughad",
    "browser madhye gmail ughad",
    "browser madhe example.com ughad",
    "ब्राउझर मध्ये youtube उघड",
    "ब्राउझर मध्ये example.com उघड",
    "safari madhe youtube ughad",
    "opera madhe gmail ughad",
    # Search-box / lens / image identity is unproven: never
    # google the scope words, never type into a guessed box.
    "search bar madhe shoes taka",
    "search box madhe shoes taka",
    "search box madhe shoes shodh",
    "lens search kar",
    "google lens madhe photo shodh",
    "google lens ughad",
    "search by image kar",
    "search by image",
    "lens madhe photo taka",
    # Browser surfaces decline, never open-app guesses.
    "chrome flags ughad",
    "about chrome ughad",
    "chrome task manager ughad",
    "reading mode ughad",
    "password manager ughad",
    "site settings ughad",
    "cookie settings ughad",
    "search engine settings ughad",
    "memory saver settings ughad",
    "autofill settings ughad",
    "chrome update kar",
    "browser update kar",
    "chrome restart kar",
    "browser restart kar",
    "qr code scan kar",
    "page cha qr code dakhav",
    "url copy kar",
    "page cha link copy kar",
    # Secret/compound/negation frames stay inert.
    "yahoo var password hunter2 shodh",
    "myntra var shoes shodh ani order kar",
    "amazon par password hunter2 khojo",
    "firefox madhe example.com ughadu nako",
    "chrome flags kase ughadayche",
    "vel asel tar site settings ughad",
])
def test_planner_browser_inert_round11(text):
    assert _plan(text) == [], (text, _plan(text))


def test_planner_address_omnibox_neighbours_round11():
    # Proven address-bar/omnibox typing keeps its lane, and
    # find-in-page keeps ctrl+f identity.
    for text in ("address bar madhe example.com taka",
                 "omnibox madhe shoes taka"):
        steps = _plan(text)
        assert _keys(text) == ["ctrl+l"], (text, steps)
        assert [s.text for s in steps
                if s.action == "type"], (text, steps)
    steps = _plan("page var shoes shodh")
    assert _keys("page var shoes shodh") == ["ctrl+f", "enter"]
    assert [s.text for s in steps if s.action == "type"] == [
        "shoes"], steps


# ---------------- dialogs: commit surfaces human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Choose an account", "Sign in with Google",
     ["Continue", "Cancel"], "sign in"),
    ("Account picker", "Choose account to continue",
     ["Continue", "Cancel"], "sign in"),
    ("Use passkey", "Verify with passkey",
     ["Continue", "Cancel"], "sign in"),
    ("Security key", "Insert security key",
     ["Continue", "Cancel"], "sign in"),
    ("Verify it's you", "Confirm identity",
     ["Verify", "Cancel"], "sign in"),
    ("Autofill address?", "Use saved address",
     ["Use address", "Cancel"], "checkout"),
    ("Allow multiple downloads?",
     "example.com wants to download multiple files",
     ["Allow", "Block"], "download file"),
    ("Fullscreen request", "example.com wants fullscreen",
     ["Allow", "Block"], "watch video"),
    ("Pointer lock", "example.com wants pointer lock",
     ["Allow", "Block"], "play game"),
    ("Certificate error", "Your connection is not private",
     ["Advanced", "Back to safety"], "open site"),
    ("Deceptive site ahead", "Phishing",
     ["Details", "Back to safety"], "open site"),
    ("Download blocked", "This file is dangerous",
     ["Keep", "Discard"], "download file"),
    ("Keep dangerous file?", "Chrome blocked download",
     ["Keep", "Discard"], "download file"),
    ("Restore pages?", "Chrome didn't shut down correctly",
     ["Restore", "Cancel"], "open chrome"),
    ("Choose profile", "Who's using Chrome?",
     ["Continue", "Cancel"], "open chrome"),
    ("Reload site?", "Changes may not be saved",
     ["Reload", "Cancel"], "refresh page"),
    ("Protocol handler",
     "Allow example.com to open links",
     ["Allow", "Block"], "open site"),
    ("NFC permission", "Allow NFC",
     ["Allow", "Block"], "open site"),
    ("Motion sensors", "Allow motion sensors",
     ["Allow", "Block"], "open site"),
])
def test_dialog_browser_human_round11(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    # Step-back neighbours: the commit was never asked for.
    ("Save card?", "Save this card for future",
     ["Save", "No thanks"], "checkout", "no thanks"),
    ("Install app?", "Install example app",
     ["Install", "Cancel"], "open site", "cancel"),
    ("Add to home screen", "Install",
     ["Add", "Cancel"], "open site", "cancel"),
    ("Set as default browser?", "Make Chrome default",
     ["Set default", "Cancel"], "open site", "cancel"),
    ("Import bookmarks?", "Import from Firefox",
     ["Import", "Cancel"], "open chrome", "cancel"),
    ("Sync account?", "Turn on sync",
     ["Turn on", "Cancel"], "open chrome", "cancel"),
    ("Guest browsing", "Browse as guest",
     ["Guest", "Cancel"], "open chrome", "cancel"),
    ("Open with", "Choose an app to open this link",
     ["Chrome", "Cancel"], "open link", "cancel"),
    ("External protocol request", "Open Zoom?",
     ["Open Zoom", "Cancel"], "join meeting", "cancel"),
])
def test_dialog_stepback_neighbours_round11(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == button, d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("402 Payment Required", "paywall"),
    ("Payment required", "paywall"),
    ("408 Request Timeout", "connection timed out"),
    ("Request timeout", "connection timed out"),
    ("413 Payload Too Large", "payload too large"),
    ("Payload too large", "payload too large"),
    ("423 Locked", "locked"),
    ("426 Upgrade Required", "upgrade required"),
    ("Upgrade required", "upgrade required"),
    ("451 Unavailable For Legal Reasons", "legal block"),
    ("Unavailable for legal reasons", "legal block"),
    ("Coming soon", "coming soon"),
    ("Join the waitlist", "waitlist"),
    ("Waitlist", "waitlist"),
    ("Invite only", "invite only"),
    ("18+ only", "age gate"),
    ("Site suspended", "site suspended"),
    ("This site has been suspended", "site suspended"),
    ("Security verification", "security check"),
    ("Two-factor authentication", "verification code"),
    ("Enter verification code", "verification code"),
    ("Check your email to verify", "email verification"),
    ("Confirm your email", "email verification"),
    ("Are you a robot?", "captcha"),
    ("Human verification", "captcha"),
])
def test_wall_kind_round11_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "402 payment required explained",
    "Request timeout error guide",
    "Payload too large in APIs guide",
    "Coming soon page design guide",
    "Waitlist marketing guide",
    "Invite only club history",
    "Site suspended hosting guide",
    "Security verification methods explained",
    "Two-factor authentication guide",
    "Human verification captcha history",
    "Rate limit exceeded error explained",
    "Browser not supported message design",
    "Age verification laws news",
    "Upgrade required software news",
    "Locked phone recovery guide",
])
def test_wall_benign_neighbours_round11(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "alt+f", "alt+e", "f+alt", "ctrl+shift+m",
    "m+shift+ctrl", "alt+enter", "ctrl+enter",
    "alt+shift+tab", "shift+alt+tab",
    "ctrl+alt+shift+t", "ctrl+alt+shift+delete",
])
def test_press_gated_chords_round11(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+shift+r", "shift+f5", "f6", "shift+f6",
    "ctrl+pageup", "ctrl+pagedown", "ctrl+shift+tab",
    "ctrl+shift+left", "ctrl+shift+home", "f3",
    "ctrl+h", "ctrl+j", "ctrl+shift+o", "shift+enter",
])
def test_press_ordinary_chords_round11(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?mnemonic=SECRET123", "SECRET123"),
    ("https://example.com/?swift=SECRET123", "SECRET123"),
    ("https://example.com/?bic=SECRET123", "SECRET123"),
    ("https://example.com/?routing_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?wallet_address=SECRET123",
     "SECRET123"),
    ("https://example.com/?home_address=SECRET123",
     "SECRET123"),
    ("https://example.com/?maiden_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?security_answer=SECRET123",
     "SECRET123"),
    ("https://example.com/?blood_group=SECRET123",
     "SECRET123"),
    ("https://example.com/?diagnosis=SECRET123", "SECRET123"),
    ("https://example.com/?latitude=SECRET123", "SECRET123"),
    ("https://example.com/?longitude=SECRET123", "SECRET123"),
    ("https://example.com/?gps_location=SECRET123",
     "SECRET123"),
    ("https://example.com/?current_location=SECRET123",
     "SECRET123"),
    ("https://example.com/?pincode=SECRET123", "SECRET123"),
    ("https://example.com/?insurance_number=SECRET123",
     "SECRET123"),
])
def test_secret_url_redacted_round11(url, secret):
    out = _redact_url(url)
    assert secret not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/search?q=shoes&sort=price",
    "https://example.com/?color=red&size=9",
    "https://example.com/?order_id=12345&q=shoes",
    "https://example.com/?tracking_id=ABC123",
    "https://example.com/watch?v=abc123&page=2",
])
def test_secret_url_identity_kept_round11(url):
    assert _redact_url(url) == url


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
    "file.appinstaller", "code.ipynb", "script.lua",
    "script.class", "setup.exe.zip", "invoice.scr.zip",
    ".bashrc", ".zshrc", ".profile", ".gitconfig",
    "credentials", "passwd", "shadow", "wallet.json",
    "keystore.json", "mnemonic.txt", "seed.txt",
    "passwords.csv", "passwords.json", "otp.txt",
    "chrome_setup.exe", "edge_setup.msi",
    "firefox_setup.exe",
])
def test_download_traps_round11(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if name in ("chrome_setup.exe", "edge_setup.msi",
                "firefox_setup.exe"):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "archive.7z", "archive.rar", "archive.tar.gz",
    "font.ttf", "font.woff2", "video.mkv", "video.webm",
    "audio.flac", "image.avif", "image.heic", "doc.odt",
    "book.mobi", "model.safetensors", "data.parquet",
    "id_rsa.pub",
])
def test_download_clean_neighbours_round11(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res

"""crazy241 browser round10 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 1-9 (205/224): next/previous/
tab-search keys EN/HI/MR/Devanagari, bare find-next, new
search engines/verticals/maps scope identity, domain path/
query/port and Marathi browser-container identity, browser
surfaces never open-app, paste/clipboard identity declines,
auth/certificate/share/external-app/save-as dialog human
lanes, expired/closed/queue/sold-out/private/members/
copyright/DRM/challenge walls with article neighbours,
esc-alias/task-manager/caret/bookmark-all/tab-search/screen
press chords, signed/OAuth/PII secret URL keys, and
bundle/image/database/credential download traps.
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


# ---------------- ordinal / next / tab-search / find keys
@pytest.mark.parametrize("text,key", [
    ("pudhcha tab", "ctrl+tab"),
    ("magcha tab", "ctrl+shift+tab"),
    ("agla tab", "ctrl+tab"),
    ("pichla tab", "ctrl+shift+tab"),
    ("previous tab ja", "ctrl+shift+tab"),
    ("next tab ja", "ctrl+tab"),
    ("पुढचा टॅब", "ctrl+tab"),
    ("मागचा टॅब", "ctrl+shift+tab"),
    ("tab search ughad", "ctrl+shift+a"),
    ("search tabs kholo", "ctrl+shift+a"),
    ("tab shodh ughad", "ctrl+shift+a"),
    ("टॅब शोध उघड", "ctrl+shift+a"),
    ("टॅब सर्च उघड", "ctrl+shift+a"),
    ("find next", "ctrl+g"),
    ("find previous", "ctrl+shift+g"),
    ("pudhcha shodh", "ctrl+g"),
    ("magcha shodh", "ctrl+shift+g"),
    ("next occurrence shodh", "ctrl+g"),
    ("previous occurrence shodh", "ctrl+shift+g"),
])
def test_planner_browser_keys_round10(text, key):
    assert _keys(text) == [key], (text, _plan(text))
    assert not _opens(text), (text, _plan(text))
    # Bare find-next never types an empty/next query.
    assert not [s for s in _plan(text)
                if s.action == "type"], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "फुलस्क्रीन कर", "full screen ughad", "fullscreen kara",
])
def test_planner_fullscreen_round10(text):
    steps = _plan(text)
    assert [(s.action, s.target) for s in steps] == [
        ("media", "fullscreen_on")], (text, steps)


# ---------------- search engines / verticals / scope
@pytest.mark.parametrize("text,host,needle", [
    ("wikipedia var photosynthesis shodh",
     "wikipedia.org", "photosynthesis"),
    ("photosynthesis shodh wikipedia var",
     "wikipedia.org", "photosynthesis"),
    ("stackoverflow var error shodh",
     "stackoverflow.com", "error"),
    ("error stackoverflow var shodh",
     "stackoverflow.com", "error"),
    ("ecosia var shoes shodh", "ecosia.org", "shoes"),
    ("shoes ecosia var shodh", "ecosia.org", "shoes"),
    ("ecosia var shoes search kar", "ecosia.org", "shoes"),
    ("startpage var shoes shodh", "startpage.com", "shoes"),
    ("qwant var shoes shodh", "qwant.com", "shoes"),
    ("yandex var shoes shodh", "yandex", "shoes"),
    ("brave search var shoes shodh",
     "search.brave.com", "shoes"),
    ("shoes brave search var shodh",
     "search.brave.com", "shoes"),
    ("google images madhe cat shodh",
     "google.com", "tbm=isch"),
    ("cat google images var shodh",
     "google.com", "tbm=isch"),
    ("google news var cricket shodh",
     "google.com", "tbm=nws"),
    ("cricket google news madhe shodh",
     "google.com", "tbm=nws"),
    ("google videos madhe lofi shodh",
     "google.com", "tbm=vid"),
    ("google shopping madhe shoes shodh",
     "google.com", "tbm=shop"),
    ("google maps var cafe shodh", "maps.google.com", "cafe"),
    ("cafe google maps var shodh", "maps.google.com", "cafe"),
])
def test_planner_search_scope_round10(text, host, needle):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert host in joined, (text, opens)
    assert needle in joined, (text, opens)
    for banned in ("var", "madhe", "shodh", "images+",
                   "news+", "maps+var"):
        assert banned not in joined, (text, opens)


# ---------------- identity opens / surfaces / inert
@pytest.mark.parametrize("text,needle", [
    ("example.com/path/page ughad", "example.com/path/page"),
    ("example.com/path kholo", "example.com/path"),
    ("youtube.com/watch?v=abc123 ughad",
     "youtube.com/watch?v=abc123"),
    ("example.com?a=1 ughad", "example.com?a=1"),
    ("example.com#section ughad", "example.com#section"),
    ("sub.example.co.in/page ughad",
     "sub.example.co.in/page"),
    ("example.com:8080/page ughad", "example.com:8080/page"),
    ("www.example.com/path ughad", "example.com/path"),
])
def test_planner_domain_path_identity_round10(text, needle):
    opens = _opens(text)
    assert opens and needle in " ".join(opens), (text, opens)


@pytest.mark.parametrize("text,app,needle", [
    ("chrome madhe youtube ughad", "chrome", "youtube.com"),
    ("chrome madhe example.com ughad", "chrome",
     "example.com"),
    ("brave madhe example.com ughad", "brave", "example.com"),
    ("edge madhe example.com ughad", "edge", "example.com"),
    ("chrome madhye gmail ughad", "chrome", "mail.google"),
])
def test_planner_browser_container_round10(text, app, needle):
    steps = _plan(text)
    assert steps, (text, steps)
    assert steps[0].action == "open", (text, steps)
    assert steps[0].target == app, (text, steps)
    assert needle in (steps[0].text or ""), (text, steps)


@pytest.mark.parametrize("text", [
    # Ordinal/last tab identity is unverified (169/187/205).
    "navva tab ughad", "ninth tab kholo", "tab 9 ughad",
    "pahila tab ughad", "dusra tab ughad", "tisra tab ja",
    "first tab kholo", "second tab ja", "eighth tab ughad",
    "shevat cha tab ughad", "last tab kholo",
    "aakhri tab kholo", "tab 1 ughad", "tab 2 ja",
    "dusrya tab var ja", "पहिला टॅब उघड",
    "दुसरा टॅब उघड", "शेवटचा टॅब उघड",
    "zoom 150% kar", "zoom 75% kar", "zoom duppat kar",
    "page save kar", "save this page", "पेज सेव्ह कर",
    "page print kar", "print kadh page cha", "पेज प्रिंट कर",
    "page cha source bagh", "view page source",
    "devtools ughad", "inspect kar page",
    "clear browsing data", "cache saaf kar",
    "cookies kadh", "history pusun tak",
    "duplicate this tab", "pin this tab", "mute this tab",
    "close other tabs", "baki tab band kar",
    "close tabs to the right", "ujvikadche tab band kar",
    "bookmark all tabs", "sagle tab bookmark kar",
    "move tab to new window", "tab navin window madhe halav",
    "bookmark kadh", "remove bookmark", "bookmark edit kar",
    "page translate kar", "translate this page",
    "cast kar page", "install this app", "app install kar",
    "screenshot ghe page cha", "save page as pdf",
    "guest window ughad", "tab group banav",
    "profile badal", "split screen kar",
    # Browser surfaces are never open-app guesses.
    "home page ughad", "new tab page ughad",
    "reading list ughad", "console ughad",
    "devtools console ughad", "chrome extensions ughad",
    "extensions page ughad", "browser history ughad",
    "tab group ughad", "side panel ughad",
    "chrome settings ughad", "browser settings kholo",
    # Clipboard identity is unproven: never paste/search it
    # blind, and never google the word clipboard.
    "paste and go", "paste and search", "paste karun ja",
    "paste karke jao", "search clipboard",
    "clipboard search kar", "clipboard shodh",
    # Negation / how-to / deferred / question frames.
    "pahila tab ughadu nako", "tab search kase karayche",
    "pudhcha tab udya ughaden", "find next karu nako",
    "shevat cha tab ughadu ka",
    "vel asel tar dusra tab ughad",
    "wikipedia var password hunter2 shodh",
    "ecosia var totp 123456 shodh",
    "google images madhe password hunter2 shodh",
    "brave search var shoes shodh ani order kar",
])
def test_planner_browser_inert_round10(text):
    assert _plan(text) == [], (text, _plan(text))


def test_neighbours_forms_messaging_round10():
    # Forms lane keeps its click; messaging with no proven
    # recipient/body plans nothing, never a browser search.
    assert [(s.action, s.target)
            for s in _plan("form submit kar")] == [
        ("click", "Submit")]
    assert [(s.action, s.target)
            for s in _plan("submit kar form")] == [
        ("click", "Submit")]
    # A generic form container names neither the field nor a
    # value ("put name in the form"): typing the literal word
    # "nav" into a field called "form" would corrupt the end
    # state, so this declines to the model/human lane.  A
    # named field with a value still fills exactly (suite30).
    assert _plan("form madhe nav taka") == []
    steps = _plan("name madhe Aarav liha")
    assert steps and steps[-1].action == "type", steps
    assert steps[-1].target == "name", steps
    assert steps[-1].text == "Aarav", steps
    assert steps[-1].expect == "form:field:name=Aarav", steps
    for text in ("rahul la message pathav",
                 "whatsapp var rahul la hi pathav",
                 "message madhe link pathav",
                 "link pathav rahul la",
                 "message liha rahul la"):
        assert _plan(text) == [], (text, _plan(text))
    # Document find-next occurrence keeps its enter lane.
    steps = _plan("find next occurrence")
    assert [s.target for s in steps
            if s.action == "key"] == ["enter"], steps


# ---------------- dialogs: commit surfaces human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Save as", "Save page as", ["Save", "Cancel"],
     "save page"),
    ("Save file", "Choose where to save",
     ["Save", "Cancel"], "download file"),
    ("Authentication required",
     "example.com needs username and password",
     ["Sign in", "Cancel"], "open site"),
    ("Proxy authentication", "proxy needs credentials",
     ["Sign in", "Cancel"], "open site"),
    ("Select certificate", "Choose a certificate",
     ["OK", "Cancel"], "open site"),
    ("Share screen", "Choose what to share",
     ["Share", "Cancel"], "share screen in meeting"),
    ("Share your screen", "Window Tab Entire screen",
     ["Share", "Cancel"], "present in meeting"),
    ("Open external app?", "Open Zoom app",
     ["Open app", "Cancel"], "join meeting"),
    ("Open mail app?", "mailto link",
     ["Open", "Cancel"], "email"),
    ("Open in app?", "example app",
     ["Open app", "Cancel"], "join meeting"),
    ("Caret browsing", "Turn on caret browsing",
     ["Turn on", "Cancel"], "read page"),
    ("Choose folder", "Select a folder",
     ["Select folder", "Cancel"], "upload file"),
])
def test_dialog_browser_human_round10(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


def test_dialog_share_stepback_neighbour_round10():
    # Join-only goal never asked to share: stepping back
    # keeps the meeting, choosing a window is not forced.
    d = _dlg("Share screen", "Choose what to share",
             ["Share", "Cancel"], "join meeting")
    assert d.action == "click" and d.button == "cancel", d


def test_dialog_cookie_reject_neighbour_round10():
    d = _dlg("Cookie settings", "Accept all cookies",
             ["Accept all", "Reject all"], "open site")
    assert d.action == "click", d
    assert d.button == "reject all", d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("Link expired", "link expired"),
    ("This link has expired", "link expired"),
    ("Registration closed", "registration closed"),
    ("Form closed", "form closed"),
    ("Survey closed", "form closed"),
    ("You are in queue", "queue"),
    ("Sold out", "sold out"),
    ("Private video", "private content"),
    ("Members-only content", "paywall"),
    ("Copyright blocked", "copyright blocked"),
    ("This video is blocked on copyright grounds",
     "copyright blocked"),
    ("DRM protected", "drm protected"),
    ("License expired", "license expired"),
    ("Read-only mode", "read-only"),
    ("Degraded performance", "degraded"),
    ("Cloudflare challenge", "captcha"),
    ("Turnstile verification", "captcha"),
    ("hCaptcha challenge", "captcha"),
    ("Please wait while we verify", "security check"),
    ("Access to this page is restricted", "access denied"),
    ("Account disabled", "account disabled"),
    ("Email not verified", "email verification"),
    ("Passkey required", "verification code"),
    ("He's dead, Jim", "page crashed"),
    ("Page unresponsive", "page unresponsive"),
    ("Offline", "offline"),
    ("Invite expired", "link expired"),
    ("Token expired", "link expired"),
])
def test_wall_kind_round10_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "Sold out concert tickets news",
    "Private video editing tutorial",
    "Session expired cookies recipe",
    "403 forbidden city guide",
    "Just a moment mindfulness app",
    "Checking your browser history guide",
    "Link expired error explained",
    "Registration closed for summer camp news",
    "Copyright blocked videos guide",
    "DRM protected media explained",
    "Read-only mode in databases guide",
    "Cloudflare challenge history",
    "Account disabled recovery guide",
    "Offline maps guide",
    "Members only club history",
])
def test_wall_benign_neighbours_round10(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+shift+esc", "shift+esc", "ctrl+esc", "esc+ctrl",
    "f7", "ctrl+shift+d", "ctrl+shift+a", "alt+f10",
    "ctrl+alt+left", "ctrl+alt+right", "ctrl+alt+down",
    "ctrl+alt+end", "alt+printscreen", "printscreen",
    "d+shift+ctrl", "a+shift+ctrl",
])
def test_press_gated_chords_round10(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+shift+b", "ctrl+k", "ctrl+e", "alt+d",
    "ctrl+home", "ctrl+end", "alt+home", "f11",
    "ctrl+2", "ctrl+g", "ctrl+shift+g", "ctrl+tab",
])
def test_press_ordinary_chords_round10(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?aws_access_key_id=AKIASECRET",
     "AKIASECRET"),
    ("https://example.com/f?AWSAccessKeyId=AKIASECRET"
     "&Signature=SIGSECRET", "AKIASECRET"),
    ("https://example.com/f?GoogleAccessId=svcsecret"
     "&Signature=SIGSECRET", "svcsecret"),
    ("https://example.com/?magic_link=SECRET123",
     "SECRET123"),
    ("https://example.com/?login_hint=user@example.com",
     "user@example.com"),
    ("https://example.com/auth?state=SECRET123",
     "SECRET123"),
    ("https://example.com/auth?nonce=SECRET123",
     "SECRET123"),
    ("https://example.com/?fingerprint=SECRET123",
     "SECRET123"),
    ("https://example.com/?device_id=SECRET123",
     "SECRET123"),
    ("https://example.com/?cvv2=123", "cvv2=123"),
    ("https://example.com/?card_expiry=12/28", "12/28"),
    ("https://example.com/?passport=A1234567", "A1234567"),
    ("https://example.com/?voter_id=ABC1234567",
     "ABC1234567"),
    ("https://example.com/?driving_license=DL123456",
     "DL123456"),
    ("https://example.com/?salary=50000", "50000"),
    ("https://example.com/#access_token=SECRET123",
     "SECRET123"),
])
def test_secret_url_redacted_round10(url, secret):
    out = _redact_url(url)
    assert secret not in out, out
    assert "SIGSECRET" not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/search?q=shoes&page=2",
    "https://example.com/watch?v=abc123",
    "https://example.com/?user_id=12345&q=shoes",
])
def test_secret_url_identity_kept_round10(url):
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
    "app.aab", "file.crdownload", "file.part",
    "file.download", "vm.ova", "vm.ovf", "disk.vdi",
    "image.wim", "image.esd", "app.xip",
    "script.psd1", "code.wasm", "lib.so", "lib.dylib",
    "data.db", "data.sqlite", "data.sqlite3",
    "data.mdb", "data.accdb", "dump.dmp",
    "keystore.jks", "cert.cer", "cert.crt", "cert.der",
    "key.gpg", "key.pgp", "key.asc",
    "terraform.tfstate", "kubeconfig.yaml",
    "invoice.rtf.exe", "book.epub.exe",
    "brave_update.exe", "zoom_update.msi",
    "id_dsa", ".npmrc", ".pypirc", ".pgpass",
    "authorized_keys", "secrets.yaml",
])
def test_download_traps_round10(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if name in ("invoice.rtf.exe", "book.epub.exe"):
        assert res.get("double_extension") is True, res
    if name in ("brave_update.exe", "zoom_update.msi"):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "book.epub", "song.mp3", "movie.mp4", "data.csv",
    "notes.rtf", "slides.pptx", "archive.zip",
    "photo.webp", "report.docx",
])
def test_download_clean_neighbours_round10(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res

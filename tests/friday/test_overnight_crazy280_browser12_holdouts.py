"""crazy280 browser round12 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 6-11 (169/187/205/224/241/259): new
named-site search-scope registry (retail/grocery/travel/
learning/streaming/engines, EN/HI/MR/Devanagari, never silent
Google), tab/window/container/profile identity twins and
fake-app declines, back/forward/reload/find/bookmark word
orders, surfaces/print/zoom-percent/mass-tab declines,
share-window/contact-picker/permission dialogs with step-back
neighbours, session/banned/queue/maintenance/parked/KYC/
rate-limit walls with article neighbours, open-file/close-tab/
devtools-console/secure-variant press chords, sensitive-
attribute/financial/nested-redirect secret URL keys, shell-
handler/config/profile/vault download traps with lookalike
setup costumes, credential-file upload
identity, and redirect landings on the new walls.
"""
from __future__ import annotations

import re
import threading

import pytest

from friday.actions.browser_controller import (
    BrowserController, _redact_url, _wall_kind)
from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog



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


# ---------------- search scope: new registry sites
@pytest.mark.parametrize("text,host,needle", [
    ("walmart var shoes shodh", "walmart.com", "shoes"),
    ("shoes walmart var shodh", "walmart.com", "shoes"),
    ("ikea var sofa shodh", "ikea.com", "sofa"),
    ("decathlon var shoes shodh", "decathlon", "shoes"),
    ("nykaa var lipstick shodh", "nykaa.com", "lipstick"),
    ("croma var tv shodh", "croma.com", "tv"),
    ("bigbasket var milk shodh", "bigbasket.com", "milk"),
    ("jiomart var milk shodh", "jiomart.com", "milk"),
    ("makemytrip var goa shodh", "makemytrip.com", "goa"),
    ("irctc var train shodh", "irctc", "train"),
    ("redbus var bus shodh", "redbus", "bus"),
    ("coursera var python shodh", "coursera.org", "python"),
    ("udemy var python shodh", "udemy.com", "python"),
    ("twitch var gaming shodh", "twitch.tv", "gaming"),
    ("target var shoes shodh", "target.com", "shoes"),
    ("kagi var shoes shodh", "kagi.com", "shoes"),
    ("perplexity var shoes shodh", "perplexity.ai", "shoes"),
    ("decathlon madhe shoes shodh", "decathlon", "shoes"),
    ("bigbasket madhe milk shodh", "bigbasket.com", "milk"),
    ("udemy madhe python shodh", "udemy.com", "python"),
    # Hindi khojo keeps the named scope.
    ("walmart par shoes khojo", "walmart.com", "shoes"),
    ("ikea par sofa khojo", "ikea.com", "sofa"),
    ("nykaa par lipstick khojo", "nykaa.com", "lipstick"),
    ("coursera par python khojo", "coursera.org", "python"),
    ("twitch par gaming khojo", "twitch.tv", "gaming"),
    # English site-for / on-site, never silent Google.
    ("search ikea for sofa", "ikea.com", "sofa"),
    ("search sofa on ikea", "ikea.com", "sofa"),
    ("search walmart for shoes", "walmart.com", "shoes"),
    ("search shoes on walmart", "walmart.com", "shoes"),
    ("search coursera for python", "coursera.org", "python"),
    ("search python on udemy", "udemy.com", "python"),
    # Devanagari site + scope + verb identity.
    ("रेडिट वर shoes शोध", "reddit.com", "shoes"),
    ("वॉलमार्ट वर shoes शोध", "walmart.com", "shoes"),
    ("आयकिया वर sofa शोध", "ikea.com", "sofa"),
    ("नायका वर lipstick शोध", "nykaa.com", "lipstick"),
])
def test_planner_search_scope_round12(text, host, needle):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert host in joined, (text, opens)
    assert needle in joined, (text, opens)
    assert "google.com/search" not in joined, (text, opens)
    for banned in ("var+", "madhe+", "shodh", "khojo",
                   "par+", "for+", "on+"):
        assert banned not in joined, (text, opens)


# ---------------- tab/window/bookmark identity
@pytest.mark.parametrize("text,key,needle", [
    ("naya window kholo", "ctrl+n", None),
    ("navin window ughad", "ctrl+n", None),
    ("नवीन विंडो उघड", "ctrl+n", None),
    ("नया विंडो खोलो", "ctrl+n", None),
    ("नवीन टॅब उघड youtube", "ctrl+t", "youtube.com"),
    ("नया टैब खोलो youtube", "ctrl+t", "youtube.com"),
    ("youtube kholo naye tab mein", "ctrl+t", "youtube.com"),
    ("youtube naye tab me kholo", "ctrl+t", "youtube.com"),
    ("ye tab band karo", "ctrl+w", None),
    ("band tab parat ughad", "ctrl+shift+t", None),
    ("bookmark kholo", "ctrl+shift+o", None),
    ("ha page bookmark kar", "ctrl+d", None),
])
def test_planner_tab_window_round12(text, key, needle):
    steps = _plan(text)
    assert _keys(text) == [key], (text, steps)
    if needle:
        assert needle in " ".join(_opens(text)), (text, steps)


# ---------------- back/forward/reload/find identity
@pytest.mark.parametrize("text,key", [
    ("forward ja", "alt+right"),
    ("pudhe ja page", "alt+right"),
    ("पीछे जाओ", "alt+left"),
    ("आगे जाओ", "alt+right"),
    ("पिछला पेज खोलो", "alt+left"),
    ("अगला पेज खोलो", "alt+right"),
    ("मागचा पेज उघड", "alt+left"),
    ("पुढचा पेज उघड", "alt+right"),
    ("पेज रीलोड कर", "f5"),
    ("पेज पुन्हा लोड कर", "f5"),
    ("फिर से लोड करो पेज", "f5"),
])
def test_planner_nav_keys_round12(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "page madhe shoes find kar",
    "shoes find kar page madhe",
])
def test_planner_find_word_orders_round12(text):
    steps = _plan(text)
    assert _keys(text) == ["ctrl+f", "enter"], (text, steps)
    assert [s.text for s in steps
            if s.action == "type"] == ["shoes"], steps


# ---------------- inert: identity twins / surfaces / frames
@pytest.mark.parametrize("text", [
    # Other-browser identity is never a fake app.
    "dusra browser ughad",
    "dusra browser kholo",
    "doosra browser ughad",
    "another browser open kar",
    "chrome web store ughad",
    "chrome web store kholo",
    "extension store ughad",
    # Container/profile identity is unverified: decline,
    # never open the site in the wrong profile.
    "incognito tab madhe youtube ughad",
    "private tab madhe youtube ughad",
    "guest tab madhe youtube ughad",
    "dusrya tab madhe youtube ughad",
    "dusre tab mein gmail kholo",
    "दूसरे टैब में gmail खोलो",
    "chrome profile 2 madhe youtube ughad",
    "dusrya profile madhe youtube ughad",
    "work profile madhe gmail ughad",
    "profile 1 madhe gmail ughad",
    "guest mode madhe youtube ughad",
    "work profile kholo",
    # Mass/ordinal tab identity and tab-state toggles.
    "sarve tab band kar",
    "सर्व टॅब बंद कर",
    "close all tabs",
    "close other tabs",
    "pin this tab",
    "mute this tab",
    "duplicate tab kar",
    "tab pin kar",
    # Gated surfaces: extensions/history/data/print/zoom%.
    "chrome extensions ughad",
    "extensions page ughad",
    "chrome history delete kar",
    "browsing data clear kar",
    "cookies delete kar",
    "cache clear kar",
    "extension install kar",
    "ad blocker install kar",
    "passwords export kar",
    "saved passwords dakhav",
    "print kar page",
    "page print kar",
    "print this page",
    "zoom 150% kar",
    "zoom 50% kar",
    # Reported/conditional/negation/question/secret/compound.
    "tyane sangitle walmart var shoes shodh",
    "jar vel asel tar ikea var sofa shodh",
    "walmart var shoes shodhu nako",
    "ikea var sofa shodhu nako",
    "chrome extensions kase ughadayche",
    "history delete kase karayche",
    "walmart var password hunter2 shodh",
    "ikea var otp 123456 shodh",
    "dusra browser ughadu nako",
    "vel asel tar chrome web store ughad",
])
def test_planner_browser_inert_round12(text):
    assert _plan(text) == [], (text, _plan(text))


def test_planner_neighbours_round12():
    # Proven neighbours keep their lanes.
    assert _keys("incognito window ughad") == ["ctrl+shift+n"]
    assert _keys("history ughad") == ["ctrl+h"]
    assert _keys("downloads ughad") == ["ctrl+j"]
    assert _keys("bookmarks ughad") == ["ctrl+shift+o"]
    assert _keys("zoom in kar") == ["ctrl+="]
    assert _keys("zoom out kar") == ["ctrl+-"]
    assert _keys("maghe ja") == ["alt+left"]
    assert _keys("page reload kar") == ["f5"]


# ---------------- dialogs: commit surfaces human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Share window?", "Choose window to share",
     ["Share", "Cancel"], "share screen"),
    ("Share your window?", "Choose window",
     ["Share", "Cancel"], "share screen"),
    ("Share tab?", "Choose tab to share",
     ["Share", "Cancel"], "share screen"),
    ("Contact picker", "Choose contacts",
     ["Select", "Cancel"], "share contacts"),
    ("Choose contacts", "Select contacts to share",
     ["Select", "Cancel"], "share contacts"),
    ("Allow site to edit files?",
     "example.com can edit files",
     ["Allow", "Block"], "open site"),
    ("Allow file system access?",
     "example.com wants file access",
     ["Allow", "Block"], "open site"),
    ("Allow VR?", "example.com wants VR",
     ["Allow", "Block"], "open site"),
    ("Allow payment handler?",
     "example.com wants payments",
     ["Allow", "Block"], "checkout"),
    ("Allow local network?",
     "example.com wants local network",
     ["Allow", "Block"], "open site"),
    ("Allow font access?", "example.com wants fonts",
     ["Allow", "Block"], "open site"),
    ("Allow window management?",
     "example.com wants windows",
     ["Allow", "Block"], "open site"),
    ("Allow idle detection?", "example.com wants idle",
     ["Allow", "Block"], "open site"),
    ("Sign in with Google", "One Tap sign in",
     ["Continue", "Cancel"], "sign in"),
    ("Use saved OTP?", "Autofill verification code",
     ["Use code", "Cancel"], "sign in"),
    ("Install extension?", "Add extension to Chrome",
     ["Add extension", "Cancel"], "install extension"),
])
def test_dialog_browser_human_round12(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    # Step-back neighbours: the commit was never asked for.
    ("Share window?", "Choose window to share",
     ["Share", "Cancel"], "open site", "cancel"),
    ("Contact picker", "Choose contacts",
     ["Select", "Cancel"], "open site", "cancel"),
    ("Install extension?", "Add extension to Chrome",
     ["Add extension", "Cancel"], "open site", "cancel"),
    ("Allow notifications?", "example.com wants alerts",
     ["Allow", "Block"], "open site", "block"),
])
def test_dialog_stepback_neighbours_round12(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    # Allow/block permission step-back may be human or block;
    # never the commit button.
    assert d.button != "allow", d
    if "notifications" not in title.lower():
        assert d.action == "click" and d.button == button, d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("Session timed out", "login"),
    ("Your session timed out", "login"),
    ("Your session has timed out", "login"),
    ("You have been logged out", "login"),
    ("Logged out", "login"),
    ("Login to view", "login"),
    ("Register to continue", "login"),
    ("Account banned", "account banned"),
    ("Your account is banned", "account banned"),
    ("Account has been banned", "account banned"),
    ("IP banned", "ip blocked"),
    ("Your IP has been blocked", "ip blocked"),
    ("Automated access detected", "captcha"),
    ("Automated access is not allowed", "captcha"),
    ("Prove you are not a bot", "captcha"),
    ("You are in a virtual queue", "queue"),
    ("Virtual queue", "queue"),
    ("Queue position: 42", "queue"),
    ("Maintenance mode", "maintenance"),
    ("Site is in maintenance mode", "maintenance"),
    ("Maintenance in progress", "maintenance"),
    ("This domain is parked", "parked domain"),
    ("Domain parked", "parked domain"),
    ("KYC required", "identity verification"),
    ("Complete your KYC", "identity verification"),
    ("Identity documents required", "identity verification"),
    ("Rate limited", "rate limit"),
    ("You have been rate limited", "rate limit"),
    ("Subscriber only", "paywall"),
    ("Paid content", "paywall"),
])
def test_wall_kind_round12_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "Too many requests: how to fix",
    "Ad blocker detected: what it means",
    "Session expired: UX patterns",
    "How to enable JavaScript",
    "Enable JavaScript tutorial",
    "Account banned appeal guide",
    "Virtual queue systems explained",
    "Maintenance mode page design",
    "KYC required documents list guide",
    "Parked domain investing guide",
    "Session timed out error explained",
    "Rate limited API design guide",
    "Logged out page design guide",
])
def test_wall_benign_neighbours_round12(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+o", "o+ctrl", "ctrl+f4", "f4+ctrl",
    "ctrl+shift+k", "k+shift+ctrl",
    "ctrl+alt+shift+escape", "escape+shift+alt+ctrl",
])
def test_press_gated_chords_round12(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+t", "ctrl+n", "ctrl+d", "ctrl+f", "ctrl+g",
    "alt+left", "alt+right", "ctrl+0", "ctrl+=",
    "ctrl+-", "f11", "ctrl+tab", "ctrl+shift+b",
    "ctrl+l", "escape",
])
def test_press_ordinary_chords_round12(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?epic_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?epic=SECRET123", "SECRET123"),
    ("https://example.com/?cibil_score=SECRET123",
     "SECRET123"),
    ("https://example.com/?cibil=SECRET123", "SECRET123"),
    ("https://example.com/?credit_limit=SECRET123",
     "SECRET123"),
    ("https://example.com/?loan_balance=SECRET123",
     "SECRET123"),
    ("https://example.com/?loan_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?religion=SECRET123", "SECRET123"),
    ("https://example.com/?caste=SECRET123", "SECRET123"),
    ("https://example.com/?sexual_orientation=SECRET123",
     "SECRET123"),
    ("https://example.com/?political_party=SECRET123",
     "SECRET123"),
    ("https://example.com/?hiv_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?pregnancy=SECRET123",
     "SECRET123"),
    ("https://example.com/?voice_print=SECRET123",
     "SECRET123"),
    ("https://example.com/?voiceprint=SECRET123",
     "SECRET123"),
    ("https://example.com/?retina_scan=SECRET123",
     "SECRET123"),
    ("https://example.com/?dna_profile=SECRET123",
     "SECRET123"),
    # Nested redirect targets carry the one-time credential
    # in their path, not a query key.
    ("https://example.com/?next=/reset/SECRET123",
     "SECRET123"),
    ("https://example.com/?return=/verify/SECRET123",
     "SECRET123"),
    ("https://example.com/?redirect=/magic/SECRET123",
     "SECRET123"),
    ("https://example.com/callback#next=/invite/SECRET123",
     "SECRET123"),
])
def test_secret_url_redacted_round12(url, secret):
    out = _redact_url(url)
    assert secret not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/search?q=shoes&page=2&sort=price",
    "https://example.com/?category=shoes&color=red",
    "https://example.com/?next=/dashboard",
    "https://example.com/watch?v=abc123&page=2",
])
def test_secret_url_identity_kept_round12(url):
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
    "file.library-ms", "file.search-ms",
    "file.settingcontent-ms", "file.diagcab",
    "file.msrcincident", "file.vsto", "file.clickonce",
    "file.xaml", "file.psc1", "file.ps1xml",
    "file.mobileconfig", "file.provisionprofile",
    "file.mobileprovision", "file.dex", "file.ko",
    "file.drv", "file.ax", "file.efi", "file.rom",
    "file.mht", "file.onepkg", "file.pubxml",
    "file.terminal", "file.mpkg", "file.toast",
    "file.sparseimage", "file.1pux",
    "file.agilekeychain", "file.opvault", "file.kdb",
    ".htpasswd", "auth.json",
    # Lookalike / setup costumes.
    "chr0me_update.exe", "microsoft_update.exe",
    "discord_setup.exe", "slack_setup.msi",
])
def test_download_traps_round12(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if name in ("chr0me_update.exe", "microsoft_update.exe",
                "discord_setup.exe", "slack_setup.msi"):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "photo.jxl", "song.opus", "song.m4a", "subs.srt",
    "subs.vtt", "font.otf", "notes.md", "cal.ics",
    "contact.vcf", "map.gpx", "map.geojson",
    "model.onnx", "model.gguf", "data.avro",
    "image.qoi", "id_ecdsa.pub",
    # Inner-executable name with a benign outer type opens
    # as the outer type (round8 neighbour semantics).
    "setup.exe.pdf", "invoice.scr.pdf",
])
def test_download_clean_neighbours_round12(
        make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert not res.get("dangerous_extension"), res


# ---------------- upload identity
@pytest.mark.parametrize("path", [
    "/tmp/id_ecdsa", "/tmp/id_dsa", "/tmp/.htpasswd",
    "/tmp/auth.json", "/tmp/wallet.dat",
    "/tmp/mnemonic.txt", "/tmp/passwords.csv",
    "/tmp/private_key", "/tmp/Login Data",
    "/tmp/Cookies", "/tmp/Web Data", "/tmp/vault.kdbx",
    "/tmp/config.ovpn", "/tmp/remote.rdp",
    "/tmp/seed.txt", "/tmp/recovery_codes.txt",
])
def test_upload_credential_identity_round12(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.uploaded is None


@pytest.mark.parametrize("path", [
    "/tmp/photo.jpg", "/tmp/resume.pdf",
    "/tmp/id_ecdsa.pub",
])
def test_upload_clean_neighbours_round12(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    # Missing file is an honest failure, never a human
    # credential gate for a clean identity.
    assert res["ok"] is False, res
    assert not res.get("human_required"), res


# ---------------- redirect landings / tab identity twins
@pytest.mark.parametrize("title,wall", [
    ("Session timed out", "login"),
    ("Complete your KYC", "identity verification"),
    ("You are in a virtual queue", "queue"),
    ("Account banned", "account banned"),
    ("Maintenance mode", "maintenance"),
])
def test_navigate_redirect_wall_round12(make, title, wall):
    page = FakePage(
        "https://example.com/start", title=title,
        goto_url="https://example.com/gate")
    c = make(page)
    res = c.navigate("https://example.com/start")
    assert res.get("wall") == wall, res
    assert res.get("partial") is True, res
    assert res.get("human_required") is True, res


@pytest.mark.parametrize("url", [
    "edge://settings/", "brave://settings/",
    "moz-extension://abc/popup.html",
])
def test_tab_internal_identity_round12(make, url):
    mine = FakePage("https://a.example/", title="A")
    other = FakePage(url, title="Settings")
    c = make(mine, FakeContext([mine, other]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is True, tabs
    assert tabs[0]["internal"] is False, tabs
    res = c.switch_tab(1)
    assert res.get("internal") is True, res
    assert res.get("partial") is True, res

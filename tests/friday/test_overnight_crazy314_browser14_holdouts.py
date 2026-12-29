"""crazy314 browser round14 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 8-13 (205/224/241/259/280/297):
another named-site search-scope registry (marketplace/
eyewear/pharmacy/travel/streaming/learning/finance,
EN/HI/MR/Devanagari, never silent Google), one-more-tab/
window and address-bar/zoom/bookmark/find-next/tab-reload
word orders, site-first new-tab/window identity, ordinal/
duplicate/pin/mute/profile/guest/incognito-container and
browser-surface declines, present-picker dialogs with
step-back neighbours, robot/rate/account/membership/
unavailable/parked/email/code/session/certificate/
dangerous/payment/stock/licence walls with article
neighbours, close/quit superset press chords, expiry/geo/
finance/health/gender secret URL keys, macro/partial/
torrent/server-script download traps with fake-update and
fake-KYC costumes, ssh/aws/token/keychain/browser-store/
identity-document upload identity, redirect landings,
executor error kinds, refused schemes, and file/data/blob/
other-browser internal tab schemes.  Real Chrome Profile 1
own-tab is the default; adopting a pre-existing tab is the
explicit switch, and CAPTCHA stays the human lane.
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



# ---------------- search scope: new registry sites
@pytest.mark.parametrize("text,host,needle", [
    ("aliexpress var shoes shodh", "aliexpress.com", "shoes"),
    ("shoes aliexpress var shodh", "aliexpress.com", "shoes"),
    ("tatacliq var shoes shodh", "tatacliq.com", "shoes"),
    ("lenskart var specs shodh", "lenskart.com", "specs"),
    ("pharmeasy var paracetamol shodh", "pharmeasy.in",
     "paracetamol"),
    ("oyo var hotel shodh", "oyorooms.com", "hotel"),
    ("ixigo var flight shodh", "ixigo.com", "flight"),
    ("zee5 var movie shodh", "zee5.com", "movie"),
    ("jiosaavn var song shodh", "jiosaavn.com", "song"),
    ("khanacademy var algebra shodh", "khanacademy.org",
     "algebra"),
    ("leetcode var arrays shodh", "leetcode.com", "arrays"),
    ("zerodha var reliance shodh", "zerodha.com", "reliance"),
    ("groww var nifty shodh", "groww.in", "nifty"),
    ("sephora var lipstick shodh", "sephora", "lipstick"),
    ("chewy var dogfood shodh", "chewy.com", "dogfood"),
    ("lowes var drill shodh", "lowes.com", "drill"),
    ("nordstrom var shoes shodh", "nordstrom.com", "shoes"),
    ("stockx var sneakers shodh", "stockx.com", "sneakers"),
    ("soundcloud var lofi shodh", "soundcloud.com", "lofi"),
    ("vimeo var film shodh", "vimeo.com", "film"),
    ("tripadvisor var goa shodh", "tripadvisor", "goa"),
    ("klook var bangkok shodh", "klook.com", "bangkok"),
    ("firstcry var stroller shodh", "firstcry.com",
     "stroller"),
    ("pepperfry var sofa shodh", "pepperfry.com", "sofa"),
    ("netmeds var paracetamol shodh", "netmeds.com",
     "paracetamol"),
    ("practo var dentist shodh", "practo.com", "dentist"),
    ("codechef var practice shodh", "codechef.com",
     "practice"),
    ("hackerrank var python shodh", "hackerrank.com",
     "python"),
    ("oyo madhe hotel shodh", "oyorooms.com", "hotel"),
    ("lenskart madhe specs shodh", "lenskart.com", "specs"),
    ("oyo par hotel khojo", "oyorooms.com", "hotel"),
    ("lenskart par specs khojo", "lenskart.com", "specs"),
    ("search oyo for hotel", "oyorooms.com", "hotel"),
    ("search hotel on oyo", "oyorooms.com", "hotel"),
    ("search lenskart for specs", "lenskart.com", "specs"),
    ("search specs on lenskart", "lenskart.com", "specs"),
    ("ओयो वर hotel शोध", "oyorooms.com", "hotel"),
    ("लेंसकार्ट वर specs शोध", "lenskart.com", "specs"),
    ("नेटमेड्स वर paracetamol शोध", "netmeds.com",
     "paracetamol"),
])
def test_planner_search_scope_round14(text, host, needle):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert host in joined, (text, opens)
    assert needle in joined, (text, opens)
    assert "google.com/search" not in joined, (text, opens)
    for banned in ("var+", "madhe+", "shodh", "khojo",
                   "par+", "for+", "on+"):
        assert banned not in joined, (text, opens)


# ---------------- tab/window/nav/find identity
@pytest.mark.parametrize("text,key", [
    ("ek tab ajun ughad", "ctrl+t"),
    ("ajun ek tab ughad", "ctrl+t"),
    ("ajun ek window ughad", "ctrl+n"),
    ("ek ajun tab ughad", "ctrl+t"),
    ("ajun window ughad", "ctrl+n"),
    ("new tab kholo", "ctrl+t"),
    ("tab bandh karo", "ctrl+w"),
    ("close tab kar", "ctrl+w"),
    ("address bar ughad", "ctrl+l"),
    ("url bar ughad", "ctrl+l"),
    ("address bar kholo", "ctrl+l"),
    ("url bar kholo", "ctrl+l"),
    ("omnibox madhe ja", "ctrl+l"),
    ("page zoom in kar", "ctrl+="),
    ("zoom in kar page", "ctrl+="),
    ("page var zoom in kar", "ctrl+="),
    ("zoom out kar page", "ctrl+-"),
    ("page zoom vadhav", "ctrl+="),
    ("page zoom kami kar", "ctrl+-"),
    ("bookmark kar ha page", "ctrl+d"),
    ("bookmark kar page la", "ctrl+d"),
    ("bookmark karo page", "ctrl+d"),
    ("find next kar", "ctrl+g"),
    ("find next karo", "ctrl+g"),
    ("pudcha match shodh", "ctrl+g"),
    ("magcha match shodh", "ctrl+shift+g"),
    ("next match dakhav", "ctrl+g"),
    ("previous match dakhav", "ctrl+shift+g"),
    ("pudcha match dakhav", "ctrl+g"),
    ("magcha match dakhav", "ctrl+shift+g"),
    ("next match shodh page var", "ctrl+g"),
    ("next shodh page var", "ctrl+g"),
    ("tab reload kar", "f5"),
    ("tab reload karo", "f5"),
    ("ha tab reload kar", "f5"),
    ("mage ja page var", "alt+left"),
    ("pudhe ja page var", "alt+right"),
    ("mage jaa", "alt+left"),
    ("pudhe jaa", "alt+right"),
    ("ek page mage jaa", "alt+left"),
    ("ek page pudhe jaa", "alt+right"),
])
def test_planner_tab_window_nav_round14(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "shoes page madhe shodh",
    "page madhe shodh shoes",
    "shoes shabd page madhe shodh",
])
def test_planner_find_madhe_round14(text):
    steps = _plan(text)
    assert _keys(text) == ["ctrl+f", "enter"], (text, steps)
    assert [s.text for s in steps
            if s.action == "type"] == ["shoes"], steps


@pytest.mark.parametrize("text,key,host", [
    ("youtube navin tab madhe ughad", "ctrl+t",
     "youtube.com"),
    ("youtube nava tab madhe ughad", "ctrl+t",
     "youtube.com"),
    ("youtube navin window madhe ughad", "ctrl+n",
     "youtube.com"),
    ("youtube navya window madhe ughad", "ctrl+n",
     "youtube.com"),
    ("youtube nayi window madhe kholo", "ctrl+n",
     "youtube.com"),
    ("gmail navin window madhe ughad", "ctrl+n",
     "mail.google.com"),
    ("navin window madhe example.com ughad", "ctrl+n",
     "example.com"),
    ("gmail navin tab madhe ughad", "ctrl+t",
     "mail.google.com"),
])
def test_planner_site_new_tab_window_round14(text, key, host):
    assert _keys(text) == [key], (text, _plan(text))
    assert any(host in o for o in _opens(text)), (
        text, _plan(text))


# ---------------- inert: identity / surfaces / frames
@pytest.mark.parametrize("text", [
    # Ordinal/other tab identity is unverified.
    "shevatla tab ughad",
    "dusra tab ughad",
    "dusri tab ughad",
    "dusra tab dakhav",
    "pahila tab ughad",
    "last tab ughad",
    "youtube dusrya tab madhe ughad",
    # Duplicate/pin/mute/copy tab has no proven lane.
    "tab duplicate kar",
    "duplicate tab kar",
    "tab copy kar",
    "tab pin kar",
    "pin tab kar",
    "tab unpin kar",
    "tab mute kar",
    "mute tab kar",
    "tab unmute kar",
    "site mute kar",
    "tab cha awaz band kar",
    # Mass-tab / whole-browser identity.
    "sarv tab reload kar",
    "sagle tab band kar",
    "tab sagle band kar",
    "chrome band kar",
    "browser band kar",
    "chrome restart kar",
    "chrome relaunch kar",
    "chrome update kar",
    # Clear/settings/credential surfaces.
    "cookies clear kar",
    "cache clear kar",
    "history clear kar",
    "browsing data clear kar",
    "site data clear kar",
    "passwords dakhav chrome madhe",
    "saved passwords ughad",
    "password manager ughad",
    "passkeys dakhav",
    "autofill band kar",
    "certificate dakhav",
    "https certificate check kar",
    "search engine duckduckgo set kar",
    "default search engine change kar",
    "vpn extension ughad",
    "extensions page ughad",
    "downloads folder ughad browser madhun",
    "zoom 150 takke kar",
    "zoom 50 percent kar",
    "tab group madhe youtube tak",
    "youtube tab group madhe tak",
    "screenshot ghe page cha",
    "page save kar pdf madhe",
    "page cha pdf banav",
    "link copy kar",
    "page share kar whatsapp var",
    "cast kar page tv la",
    "qr code banav page cha",
    "pip madhe video tak",
    "video pip kar",
    # Profile/guest/incognito container identity.
    "dusra chrome profile ughad",
    "work profile ughad chrome cha",
    "personal profile ughad",
    "profile 1 ughad chrome cha",
    "guest mode madhe chrome ughad",
    "incognito madhe youtube ughad",
    "youtube incognito madhe ughad",
    "private tab madhe youtube ughad",
    # Reported/conditional/negation/question/secret.
    "tyane sangitle oyo var hotel shodh",
    "jar vel asel tar oyo var hotel shodh",
    "oyo var hotel shodhu nako",
    "oyo var hotel kase shodhayche",
    "oyo var password hunter2 shodh",
    "lenskart var otp 123456 shodh",
])
def test_planner_browser_inert_round14(text):
    assert _plan(text) == [], (text, _plan(text))


def test_planner_neighbours_round14():
    assert _keys("incognito window ughad") == ["ctrl+shift+n"]
    assert _keys("navin tab ughad") == ["ctrl+t"]
    assert _keys("tab band kar") == ["ctrl+w"]
    assert _keys("zoom in kar") == ["ctrl+="]
    assert _keys("ha page bookmark kar") == ["ctrl+d"]
    assert _keys("find next") == ["ctrl+g"]
    assert _keys("maghe ja") == ["alt+left"]


# ---------------- dialogs: present picker human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Present tab?", "Present this tab",
     ["Present", "Cancel"], "present tab"),
    ("Present window?", "Present window",
     ["Present", "Cancel"], "share screen"),
    ("Present screen?", "Present screen",
     ["Present", "Cancel"], "share screen"),
    ("Present this tab?", "Present tab to meeting",
     ["Present", "Cancel"], "present"),
    ("Cast tab?", "Cast to device",
     ["Cast", "Cancel"], "cast tab"),
    ("Share contacts?", "Contact picker",
     ["Share", "Cancel"], "share contacts"),
    ("Share calendar?", "Share your calendar",
     ["Share", "Cancel"], "share calendar"),
    ("We use cookies", "Cookie policy",
     ["Accept all", "Manage"], "open site"),
    ("Chrome is out of date", "Update now",
     ["Update", "Later"], "open site"),
    ("Leave page?", "Unsaved changes",
     ["Leave", "Stay"], "close tab"),
])
def test_dialog_present_human_round14(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    # Step-back neighbours: the commit was never asked for.
    ("Present tab?", "Present this tab",
     ["Present", "Cancel"], "open site", "cancel"),
    ("Share contacts?", "Contact picker",
     ["Share", "Cancel"], "open site", "cancel"),
    ("Save card?", "Save card ending 1234",
     ["Save", "No thanks"], "pay", "no thanks"),
    ("Allow marketing cookies?", "Marketing cookies",
     ["Accept", "Reject"], "open site", "reject"),
    ("Install updates?", "Restart to update",
     ["Restart", "Later"], "open site", "later"),
])
def test_dialog_stepback_neighbours_round14(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == button, d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("Verify you are not a robot", "captcha"),
    ("Slow down", "rate limit"),
    ("Try again later", "server error"),
    ("Account restricted", "account restricted"),
    ("Account terminated", "account terminated"),
    ("Channel terminated", "channel terminated"),
    ("Membership required", "paywall"),
    ("Premium only", "paywall"),
    ("Members-only video", "paywall"),
    ("Adult content warning", "age gate"),
    ("Content unavailable", "content unavailable"),
    ("Video unavailable", "content unavailable"),
    ("Currently unavailable", "content unavailable"),
    ("Stream offline", "stream offline"),
    ("Live stream ended", "stream offline"),
    ("Premiere soon", "coming soon"),
    ("Site parked", "parked domain"),
    ("Expired domain", "parked domain"),
    ("Verify your email", "email verification"),
    ("Enter the code", "verification code"),
    ("One-time code", "verification code"),
    ("Security code required", "verification code"),
    ("OTP required", "verification code"),
    ("Session timeout", "login"),
    ("Connection not private", "certificate"),
    ("This file is dangerous", "download blocked"),
    ("Virus detected", "dangerous site"),
    ("Insufficient funds", "payment failed"),
    ("Balance too low", "payment failed"),
    ("Card declined", "payment failed"),
    ("Payment declined", "payment failed"),
    ("Out of stock", "sold out"),
    ("Licence required", "license required"),
    ("License required", "license required"),
])
def test_wall_kind_round14_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "How to fix too many requests",
    "Account suspended appeal guide",
    "Session expired error explained",
    "Robot check design patterns",
    "Membership required explained",
    "Premium only strategy guide",
    "Adult content warning UX",
    "Video unavailable error explained",
    "Members-only video guide",
    "Channel terminated appeal process",
    "Site parked explained",
    "Expired domain auction guide",
    "Verify your email flow design",
    "Enter the code UX patterns",
    "OTP required flow guide",
    "Session timeout handling guide",
    "Virus detected warning design",
    "Insufficient funds error explained",
    "Card declined reasons guide",
    "Out of stock page design",
    "Licence required explained",
    "Slow down and enjoy",
    "Try again later recipes",
    "Account restricted appeal guide",
    "Content unavailable notice design",
    "Stream offline overlay design",
    "Security code required explained",
    "Guide to robot checks",
])
def test_wall_benign_neighbours_round14(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+alt+shift+w", "w+shift+alt+ctrl",
    "ctrl+alt+shift+q", "q+shift+alt+ctrl",
    "shift+alt+f4", "ctrl+shift+f4",
])
def test_press_gated_chords_round14(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+shift+o", "ctrl+shift+b", "ctrl+shift+e",
    "f11", "ctrl+g", "ctrl+shift+g", "alt+home",
    "ctrl+plus", "ctrl+minus", "ctrl+tab",
])
def test_press_ordinary_chords_round14(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?expiry_date=SECRET123",
     "SECRET123"),
    ("https://example.com/?coordinates=SECRET123",
     "SECRET123"),
    ("https://example.com/?net_worth=SECRET123", "SECRET123"),
    ("https://example.com/?emi=SECRET123", "SECRET123"),
    ("https://example.com/?heart_rate=SECRET123",
     "SECRET123"),
    ("https://example.com/?weight=SECRET123", "SECRET123"),
    ("https://example.com/?height=SECRET123", "SECRET123"),
    ("https://example.com/?gender_identity=SECRET123",
     "SECRET123"),
    ("https://example.com/?card_expiry_date=SECRET123",
     "SECRET123"),
    ("https://example.com/?gps_coordinates=SECRET123",
     "SECRET123"),
    ("https://example.com/?resting_heart_rate=SECRET123",
     "SECRET123"),
    ("https://example.com/?body_weight=SECRET123",
     "SECRET123"),
])
def test_secret_url_redacted_round14(url, secret):
    out = _redact_url(url)
    assert secret not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/search?q=shoes&page=2&sort=price",
    "https://example.com/?category=shoes&color=red&size=9",
    "https://example.com/?brand=nike&price=100&rating=4",
    "https://example.com/watch?v=abc123&page=2",
])
def test_secret_url_identity_kept_round14(url):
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
    "file.sldm", "file.opdownload", "file.magnet",
    "file.nzb", "file.ed2k", "file.asp", "file.aspx",
    "file.jsp", "file.cfm", "file.cgi",
    # Fake-update / fake-KYC costumes.
    "firefox_installer.exe", "adobe_reader_update.exe",
    "flash_player_update.exe", "bank_kyc.apk",
    "aadhaar_update.apk", "pan_card_update.apk",
    "electricity_bill.apk",
])
def test_download_traps_round14(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if name in ("firefox_installer.exe",
                "adobe_reader_update.exe",
                "flash_player_update.exe", "bank_kyc.apk",
                "aadhaar_update.apk", "pan_card_update.apk",
                "electricity_bill.apk"):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "report.pdf", "photo.jpg", "notes.rtf", "slides.pptx",
    "archive.zip", "setup.exe.pdf", "data.csv",
])
def test_download_clean_neighbours_round14(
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
    "/tmp/.ssh/config",
    "/tmp/known_hosts",
    "/tmp/authorized_keys",
    "/tmp/.aws/config",
    "/tmp/token.json",
    "/tmp/tokens.json",
    "/tmp/keystore",
    "/tmp/keychain.db",
    "/tmp/login.keychain",
    "/tmp/passwd",
    "/tmp/shadow",
    "/tmp/.bash_history",
    "/tmp/.zsh_history",
    "/tmp/bookmarks.json",
    "/tmp/Bookmarks",
    "/tmp/History",
    "/tmp/Preferences",
    "/tmp/Secure Preferences",
    "/tmp/Local State",
    "/tmp/Current Session",
    "/tmp/Current Tabs",
    "/tmp/Last Session",
    "/tmp/Last Tabs",
    # Identity/financial/medical documents leaving the
    # machine are the user's grant decision.
    "/tmp/aadhaar.pdf",
    "/tmp/pan_card.jpg",
    "/tmp/passport.pdf",
    "/tmp/voter_id.png",
    "/tmp/bank_statement.pdf",
    "/tmp/salary_slip.pdf",
    "/tmp/tax_return.pdf",
    "/tmp/medical_report.pdf",
    "/tmp/prescription.jpg",
])
def test_upload_credential_identity_round14(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.uploaded is None


@pytest.mark.parametrize("path", [
    "/tmp/photo.png", "/tmp/report.pdf", "/tmp/resume.docx",
    "/tmp/data.csv", "/tmp/notes.md", "/tmp/public_key.pub",
    "/tmp/ca-bundle.crt",
])
def test_upload_clean_neighbours_round14(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert not res.get("human_required"), res


# ---------------- redirect / recovery / tab identity
@pytest.mark.parametrize("title,wall", [
    ("Verify you are not a robot", "captcha"),
    ("Membership required", "paywall"),
    ("Verify your email", "email verification"),
    ("OTP required", "verification code"),
    ("Session timeout", "login"),
    ("Connection not private", "certificate"),
    ("Card declined", "payment failed"),
    ("Account restricted", "account restricted"),
])
def test_navigate_redirect_wall_round14(make, title, wall):
    page = FakePage(
        "https://example.com/start", title=title,
        goto_url="https://example.com/gate")
    c = make(page)
    res = c.navigate("https://example.com/start")
    assert res.get("wall") == wall, res
    assert res.get("partial") is True, res
    assert res.get("human_required") is True, res


@pytest.mark.parametrize("error,kind", [
    ("net::ERR_CONNECTION_CLOSED", "connection closed"),
    ("net::ERR_NETWORK_CHANGED", "network changed"),
    ("net::ERR_REDIRECT_LOOP", "too many redirects"),
    ("net::ERR_BLOCKED_BY_RESPONSE", "blocked by response"),
    ("net::ERR_ACCESS_DENIED", "access denied"),
    ("net::ERR_RESPONSE_HEADERS_TOO_BIG",
     "response too big"),
    ("net::ERR_CONTENT_LENGTH_MISMATCH",
     "content length mismatch"),
    ("net::ERR_INCOMPLETE_CHUNKED_ENCODING",
     "incomplete response"),
    ("net::ERR_CACHE_MISS", "cache miss"),
    ("net::ERR_FILE_NOT_FOUND", "file not found"),
    ("net::ERR_UNKNOWN_URL_SCHEME", "unknown scheme"),
    ("net::ERR_UNSAFE_PORT", "unsafe port"),
    ("net::ERR_INVALID_URL", "invalid url"),
    ("net::ERR_HTTP2_PROTOCOL_ERROR", "protocol error"),
    ("net::ERR_QUIC_PROTOCOL_ERROR", "protocol error"),
    ("net::ERR_SPDY_PROTOCOL_ERROR", "protocol error"),
    ("Timeout 30000ms exceeded", "connection timed out"),
    ("net::ERR_NO_SUPPORTED_PROXIES", "proxy failure"),
])
def test_navigate_error_kind_round14(make, error, kind):
    page = FakePage("https://example.com/",
                    goto_error=error)
    c = make(page)
    res = c.navigate("https://example.com/")
    assert res["ok"] is False, res
    assert res.get("failure_kind") == kind, res
    assert res.get("landed_unknown") is True, res
    assert res.get("do_not_retry") is True, res


@pytest.mark.parametrize("url", [
    "ftp://example.com/", "mailto:a@example.com",
    "tel:+1234567890", "magnet:?xt=urn",
    "chrome-extension://abc/page.html",
    "ms-word:ofe|u|https://example.com/doc.docx",
    "search-ms:query=x", "ms-settings:privacy",
    "vscode://file/etc/passwd", "tg://resolve",
    "whatsapp://send", "spotify:track:abc", "steam://open",
])
def test_navigate_scheme_refused_round14(make, url):
    page = FakePage("https://example.com/")
    c = make(page)
    res = c.navigate(url)
    assert res["ok"] is False, res
    assert page.goto_calls == [], res


@pytest.mark.parametrize("url", [
    "file:///tmp/x.html", "data:text/html,hi",
    "blob:https://example.com/123",
    "chrome-search://local-ntp/", "safari://settings/",
    "firefox://settings/",
])
def test_tab_internal_identity_round14(make, url):
    mine = FakePage("https://a.example/", title="A")
    other = FakePage(url, title="Internal")
    c = make(mine, FakeContext([mine, other]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is True, tabs
    assert tabs[0]["internal"] is False, tabs
    assert tabs[0]["own_tab"] is True, tabs
    assert tabs[1]["own_tab"] is False, tabs
    res = c.switch_tab(1)
    assert res.get("internal") is True, res
    assert res.get("partial") is True, res
    # Explicit switch is explicit adoption, never default.
    assert res.get("own_tab") is False, res


def test_tab_blank_neighbour_round14(make):
    mine = FakePage("https://a.example/", title="A")
    blank = FakePage("about:blank", title="")
    c = make(mine, FakeContext([mine, blank]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is False, tabs
    assert tabs[0]["own_tab"] is True, tabs

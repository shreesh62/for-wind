"""crazy332 browser round15 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 8-14: another named-site search-scope
registry (jobs/classifieds/travel/streaming/learning/finance/
dev/commerce, EN/HI/MR/Devanagari, never silent Google),
one-more-tab/window aur orders, bookmark/match/reload/back/
forward/history/downloads/find-bar word orders, nth/left/right/
duplicate-title tab and profile/incognito/extension/settings
identity declines, search-box vs address-bar identity, picker
(photo/colour/language/currency/country/printer/workspace/
share-location) human lane, subscription/private/removed/
credential/not-found/server/network walls with article
neighbours, press superset chords, health/family/
status secret URL keys, server-script/macro download traps
with fake-alert/KYC/support costumes, identity-document
upload identity, redirect landings, executor error kinds,
refused schemes, and other-browser internal tab schemes.
Real Chrome Profile 1 own-tab is the default; adopting a
pre-existing tab is explicit only, CAPTCHA stays human, and
EN open-site-in-a-new-tab stays honest no-plan (crazy314).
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
    ("snapdeal var shoes shodh", "snapdeal.com", "shoes"),
    ("shoes snapdeal var shodh", "snapdeal.com", "shoes"),
    ("naukri var jobs shodh", "naukri.com", "jobs"),
    ("indeed var jobs shodh", "indeed.com", "jobs"),
    ("internshala var internship shodh",
     "internshala.com", "internship"),
    ("olx var cycle shodh", "olx.in", "cycle"),
    ("justdial var dentist shodh", "justdial.com",
     "dentist"),
    ("indiamart var supplier shodh", "indiamart.com",
     "supplier"),
    ("cleartrip var hotel shodh", "cleartrip.com", "hotel"),
    ("goibibo var hotel shodh", "goibibo.com", "hotel"),
    ("hostelworld var hostel shodh", "hostelworld.com",
     "hostel"),
    ("gaana var song shodh", "gaana.com", "song"),
    ("mxplayer var movie shodh", "mxplayer.in", "movie"),
    ("crunchyroll var anime shodh", "crunchyroll.com",
     "anime"),
    ("skillshare var drawing shodh", "skillshare.com",
     "drawing"),
    ("edx var algebra shodh", "edx.org", "algebra"),
    ("quizlet var flashcards shodh", "quizlet.com",
     "flashcards"),
    ("chegg var calculus shodh", "chegg.com", "calculus"),
    ("scribd var notes shodh", "scribd.com", "notes"),
    ("upstox var reliance shodh", "upstox.com", "reliance"),
    ("moneycontrol var nifty shodh", "moneycontrol.com",
     "nifty"),
    ("coinbase var bitcoin shodh", "coinbase.com",
     "bitcoin"),
    ("gitlab var python shodh", "gitlab.com", "python"),
    ("kaggle var dataset shodh", "kaggle.com", "dataset"),
    ("huggingface var model shodh", "huggingface.co",
     "model"),
    ("arxiv var transformer shodh", "arxiv.org",
     "transformer"),
    ("newegg var laptop shodh", "newegg.com", "laptop"),
    ("staples var chair shodh", "staples.com", "chair"),
    ("petco var dogfood shodh", "petco.com", "dogfood"),
    ("urbancompany var plumber shodh",
     "urbancompany.com", "plumber"),
    ("nobroker var flat shodh", "nobroker.in", "flat"),
    ("cardekho var car shodh", "cardekho.com", "car"),
    ("bewakoof var tshirt shodh", "bewakoof.com",
     "tshirt"),
    ("mamaearth var shampoo shodh", "mamaearth.in",
     "shampoo"),
    ("tataneu var shoes shodh", "tataneu.com", "shoes"),
    ("snapdeal madhe shoes shodh", "snapdeal.com",
     "shoes"),
    ("naukri madhe jobs shodh", "naukri.com", "jobs"),
    ("snapdeal par shoes khojo", "snapdeal.com", "shoes"),
    ("naukri par jobs khojo", "naukri.com", "jobs"),
    ("search snapdeal for shoes", "snapdeal.com", "shoes"),
    ("search shoes on snapdeal", "snapdeal.com", "shoes"),
    ("search naukri for jobs", "naukri.com", "jobs"),
    ("search jobs on naukri", "naukri.com", "jobs"),
    ("स्नॅपडील वर shoes शोध", "snapdeal.com", "shoes"),
    ("नौकरी वर jobs शोध", "naukri.com", "jobs"),
])
def test_planner_search_scope_round15(text, host, needle):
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
    ("ek tab aur kholo", "ctrl+t"),
    ("aur ek tab kholo", "ctrl+t"),
    ("tab ek aur ughad", "ctrl+t"),
    ("ek window aur kholo", "ctrl+n"),
    ("window ek aur kholo", "ctrl+n"),
    ("aur ek window kholo", "ctrl+n"),
    ("page ko bookmark me daalo", "ctrl+d"),
    ("bookmark me add kar page", "ctrl+d"),
    ("bookmark kar do page", "ctrl+d"),
    ("page bookmark kar do", "ctrl+d"),
    ("agla match dikhao", "ctrl+g"),
    ("pichla match dikhao", "ctrl+shift+g"),
    ("next match dikha do", "ctrl+g"),
    ("previous match dikha do", "ctrl+shift+g"),
    ("match agla shodh", "ctrl+g"),
    ("match pichla shodh", "ctrl+shift+g"),
    ("पुढचा मॅच दाखव", "ctrl+g"),
    ("reload kar tab ko", "f5"),
    ("tab ko reload karo", "f5"),
    ("refresh kar tab", "f5"),
    ("tab refresh kar", "f5"),
    ("ha tab refresh kar", "f5"),
    ("टॅब रिलोड कर", "f5"),
    ("peeche ja page par", "alt+left"),
    ("aage ja page par", "alt+right"),
    ("back ja page var", "alt+left"),
    ("forward ja page var", "alt+right"),
    ("history ughad browser chi", "ctrl+h"),
    ("downloads dakhav browser che", "ctrl+j"),
    ("downloads ughad browser che", "ctrl+j"),
    ("bookmarks dakhav sagle", "ctrl+shift+o"),
    ("bookmarks ughad browser che", "ctrl+shift+o"),
    ("find bar kholo page var", "ctrl+f"),
    ("zoom badha page ka", "ctrl+="),
    ("zoom ghata page ka", "ctrl+-"),
    ("address bar var click kar", "ctrl+l"),
    ("url bar var click kar", "ctrl+l"),
])
def test_planner_tab_window_nav_round15(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "shoes document madhe shodh",
    "document madhe shoes shodh",
    "shoes shabd document madhe shodh",
    "page madhe shoes khojo",
])
def test_planner_find_document_round15(text):
    steps = _plan(text)
    assert _keys(text) == ["ctrl+f", "enter"], (text, steps)
    assert [s.text for s in steps
            if s.action == "type"] == ["shoes"], steps


# ---------------- inert: identity / surfaces / frames
@pytest.mark.parametrize("text", [
    # Nth/left/right/duplicate-title tab identity.
    "tab number teen ughad",
    "teen number cha tab ughad",
    "tab 3 var ja",
    "dusrya window madhe youtube ughad",
    "left wala tab band kar",
    "right wala tab band kar",
    "youtube wala tab band kar",
    "duplicate title wala tab ughad",
    # Profile/incognito/guest container identity.
    "work chrome profile madhe youtube ughad",
    "profile 2 madhe gmail ughad",
    "incognito tab kholo youtube sathi",
    "private window madhe gmail kholo",
    "guest profile madhe youtube kholo",
    # Extension/settings/default-surface identity.
    "chrome extensions madhe adblock band kar",
    "extension settings ughad",
    "site settings madhe camera allow kar",
    "chrome settings madhe search engine badal",
    "default browser chrome set kar",
    "homepage set kar example.com",
    "startup page set kar",
    "new tab page badal",
    # Zoom/print/save/bookmark/history/download scope.
    "zoom 125 percent set kar",
    "page print kadh printer var",
    "print preview madhe landscape set kar",
    "page save kar html madhe",
    "webpage download kar offline sathi",
    "bookmark folder madhe page tak",
    "history madhun youtube kadh",
    "downloads madhun file delete kar",
    "bookmark edit kar nav badal",
    # Reported/conditional/past/question/negation.
    "tyane kal sangitle history kholo",
    "jar page load zala tar reload kar",
    "kal mi tab band kela hota",
    "reload karaycha hota page",
    "maybe zoom in kar",
    "zoom in karu ka page var",
    "history kholu ka",
    "zoom in karu nako page var",
    "tab band karu nako",
    "history mat kholo",
    "bookmark mat karo page ko",
    "reload mat karo page",
    # Compound gated tails / secret scope.
    "zoom in kar ani cookies clear kar",
    "history kholo ani history clear karo",
    "new tab kholo ani password manager kholo",
    "search shoes on snapdeal and clear history",
    "snapdeal var otp 123456 shodh",
    "naukri var password hunter2 shodh",
    # Search-box (not address-bar) identity.
    "search box madhe shoes type kar",
    "site cha search bar madhe shoes liha",
    "google search box madhe shoes taka",
    "search bar ughad page cha",
    # Picker/login/CAPTCHA human lane, generic sign-in.
    "file picker madhe report.pdf nivad",
    "upload dialog madhe photo select kar",
    "captcha solve kar page var",
    "otp taka login sathi",
    "2fa code bhar page var",
    "sign in kar gmail madhe password takun",
    "sign in kar",
    "login kar page var",
    "gmail madhe sign in kar",
    # EN open-site-in-new-tab stays honest no-plan.
    "open youtube in a new tab",
    "open gmail in a new tab",
])
def test_planner_browser_inert_round15(text):
    assert _plan(text) == [], (text, _plan(text))


def test_planner_neighbours_round15():
    assert _keys("navin tab ughad") == ["ctrl+t"]
    assert _keys("tab band kar") == ["ctrl+w"]
    assert _keys("zoom in kar") == ["ctrl+="]
    assert _keys("ha page bookmark kar") == ["ctrl+d"]
    assert _keys("find next") == ["ctrl+g"]
    assert _keys("maghe ja") == ["alt+left"]
    assert _keys("incognito window ughad") == ["ctrl+shift+n"]


# ---------------- dialogs: picker human lane
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Choose photos?", "Photo picker",
     ["Select", "Cancel"], "choose photo"),
    ("Choose colour?", "Color picker",
     ["OK", "Cancel"], "choose colour"),
    ("Choose language?", "Language picker",
     ["Select", "Cancel"], "choose language"),
    ("Choose currency?", "Currency picker",
     ["Select", "Cancel"], "choose currency"),
    ("Choose country?", "Country picker",
     ["Select", "Cancel"], "choose country"),
    ("Choose printer?", "Printer picker",
     ["Print", "Cancel"], "print page"),
    ("Choose workspace?", "Workspace picker",
     ["Select", "Cancel"], "choose workspace"),
    ("Share location?", "Share your location",
     ["Share", "Cancel"], "share location"),
    ("Choose a file?", "Select a file to upload",
     ["Open", "Cancel"], "upload report"),
    ("Upload files?", "Select files",
     ["Upload", "Cancel"], "upload files"),
])
def test_dialog_picker_human_round15(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    # Step-back neighbours: the commit was never asked for.
    ("Choose photos?", "Photo picker",
     ["Select", "Cancel"], "open site", "cancel"),
    ("Choose language?", "Language picker",
     ["Select", "Cancel"], "open site", "cancel"),
    ("Choose printer?", "Printer picker",
     ["Print", "Cancel"], "open site", "cancel"),
    ("Share location?", "Share your location",
     ["Share", "Cancel"], "open site", "cancel"),
    ("Choose a file?", "Select a file to upload",
     ["Open", "Cancel"], "open site", "cancel"),
])
def test_dialog_stepback_neighbours_round15(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == button, d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("Login to download", "login"),
    ("Subscription expired", "subscription expired"),
    ("Trial expired", "subscription expired"),
    ("Free trial ended", "subscription expired"),
    ("Account deactivated", "account deactivated"),
    ("Account closed", "account closed"),
    ("Profile private", "private content"),
    ("This account is private", "private content"),
    ("Post deleted", "content removed"),
    ("Page deleted", "content removed"),
    ("Video removed", "content removed"),
    ("Content removed", "content removed"),
    ("Copyright claim", "copyright blocked"),
    ("Blocked in your country", "region block"),
    ("Too many downloads", "download limit"),
    ("Download limit reached", "download limit"),
    ("Bandwidth exceeded", "quota exceeded"),
    ("Storage quota exceeded", "quota exceeded"),
    ("Email verification required", "email verification"),
    ("Phone verification required", "phone verification"),
    ("Verify your phone", "phone verification"),
    ("Security alert", "security check"),
    ("Suspicious activity detected", "security check"),
    ("Unusual sign-in activity", "security check"),
    ("Password incorrect", "invalid credentials"),
    ("Incorrect password", "invalid credentials"),
    ("Invalid credentials", "invalid credentials"),
    ("Account not found", "not found"),
    ("User not found", "not found"),
    ("Channel not found", "not found"),
    ("Video not found", "not found"),
    ("Server busy", "server error"),
    ("Server overloaded", "server error"),
    ("Database error", "server error"),
    ("Connection error", "network error"),
    ("Network error", "network error"),
    ("Offline mode", "offline"),
    ("No connection", "offline"),
    ("DNS error", "dns failure"),
    ("SSL error", "certificate"),
])
def test_wall_kind_round15_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "How subscription expiry works",
    "Trial expired email examples",
    "Account deactivated recovery steps",
    "Password incorrect message design",
    "Video removed appeal guide",
    "Download limit reached explained",
    "Security alert design patterns",
    "Invalid credentials error handling",
    "Server busy page design",
    "Network error message guide",
])
def test_wall_benign_neighbours_round15(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+alt+w", "alt+shift+w", "ctrl+alt+q",
    "ctrl+alt+p", "ctrl+alt+s", "ctrl+alt+o",
    "ctrl+alt+n", "ctrl+alt+escape", "ctrl+alt+tab",
    "ctrl+alt+printscreen", "shift+printscreen",
    "ctrl+shift+printscreen",
])
def test_press_gated_chords_round15(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+d", "ctrl+h", "ctrl+j", "ctrl+l", "ctrl+f",
    "ctrl+r", "ctrl+shift+r", "f5", "ctrl+tab",
    "ctrl+shift+tab", "alt+left", "alt+right", "ctrl+0",
    "ctrl+n", "ctrl+t", "alt+pageup", "alt+pagedown",
    "ctrl+1", "ctrl+9",
])
def test_press_ordinary_chords_round15(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?precise_latitude=SECRET123",
     "SECRET123"),
    ("https://example.com/?precise_longitude=SECRET123",
     "SECRET123"),
    ("https://example.com/?cholesterol_level=SECRET123",
     "SECRET123"),
    ("https://example.com/?glucose_level=SECRET123",
     "SECRET123"),
    ("https://example.com/?medication_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?allergy_info=SECRET123",
     "SECRET123"),
    ("https://example.com/?marital_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?tax_bracket=SECRET123",
     "SECRET123"),
    ("https://example.com/?mortgage_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?private_notes=SECRET123",
     "SECRET123"),
    ("https://example.com/?diary_entry=SECRET123",
     "SECRET123"),
    ("https://example.com/?hometown=SECRET123",
     "SECRET123"),
    ("https://example.com/?nationality=SECRET123",
     "SECRET123"),
    ("https://example.com/?visa_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?religious_belief=SECRET123",
     "SECRET123"),
    ("https://example.com/?fertility_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?bmi_value=SECRET123",
     "SECRET123"),
    ("https://example.com/?insulin_dose=SECRET123",
     "SECRET123"),
    ("https://example.com/?vaccination_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?child_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?bonus_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?equity_grant=SECRET123",
     "SECRET123"),
    ("https://example.com/?pf_balance=SECRET123",
     "SECRET123"),
    ("https://example.com/?arrest_record=SECRET123",
     "SECRET123"),
    ("https://example.com/?immigration_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?citizenship_status=SECRET123",
     "SECRET123"),
    ("https://example.com/?employer_name=SECRET123",
     "SECRET123"),
])
def test_secret_url_redacted_round15(url, secret):
    out = _redact_url(url)
    assert secret not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/?lang=en&currency=inr&theme=dark",
    "https://example.com/?view=grid&tab=reviews&section=specs",
    "https://example.com/search?q=shoes&page=2&sort=price",
])
def test_secret_url_identity_kept_round15(url):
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
    "file.shtml", "file.phtml", "file.mjs", "file.cjs",
    "file.ahk", "file.au3",
    # Fake-alert / fake-KYC / fake-support costumes.
    "microsoft_defender_update.exe",
    "windows_security_alert.exe", "bank_alert.apk",
    "kyc_update.apk", "aadhaar_kyc.apk", "pan_update.apk",
    "income_tax_refund.apk", "courier_delivery.apk",
    "gas_bill.apk", "zoom_meeting_update.exe",
    "anydesk_support.exe", "teamviewer_support.exe",
    "quick_support.exe", "remote_support.exe",
])
def test_download_traps_round15(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if name not in ("file.shtml", "file.phtml", "file.mjs",
                    "file.cjs", "file.ahk", "file.au3"):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "invoice.pdf", "photo.webp", "song.mp3", "video.mp4",
    "sheet.xlsx", "notes.txt", "archive.7z", "font.ttf",
    "logo.png", "manual.pdf",
])
def test_download_clean_neighbours_round15(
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
    "/tmp/sessionstore.jsonlz4",
    "/tmp/driving_licence.jpg",
    "/tmp/driving_license.jpg",
    "/tmp/voter_card.png",
    "/tmp/aadhar_card.pdf",
    "/tmp/pan.jpg",
    "/tmp/passport_scan.pdf",
    "/tmp/bank_passbook.pdf",
    "/tmp/cheque_book.jpg",
    "/tmp/income_certificate.pdf",
    "/tmp/caste_certificate.pdf",
    "/tmp/medical_certificate.pdf",
    "/tmp/birth_certificate.pdf",
    "/tmp/marriage_certificate.pdf",
    "/tmp/marksheet.pdf",
    "/tmp/transcript.pdf",
    "/tmp/offer_letter.pdf",
    "/tmp/payslip.pdf",
    "/tmp/form16.pdf",
    "/tmp/itr.pdf",
    "/tmp/property_deed.pdf",
    "/tmp/rent_agreement.pdf",
    "/tmp/visa_copy.pdf",
    "/tmp/insurance_policy.pdf",
    "/tmp/health_insurance_card.jpg",
])
def test_upload_credential_identity_round15(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.uploaded is None


@pytest.mark.parametrize("path", [
    "/tmp/logo.svg", "/tmp/presentation.pptx",
    "/tmp/spreadsheet.xlsx", "/tmp/manual.pdf",
    "/tmp/brochure.pdf", "/tmp/menu.pdf",
    "/tmp/timetable.pdf", "/tmp/cat.jpg",
])
def test_upload_clean_neighbours_round15(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert not res.get("human_required"), res


# ---------------- redirect / recovery / tab identity
@pytest.mark.parametrize("title,wall", [
    ("Subscription expired", "subscription expired"),
    ("Account deactivated", "account deactivated"),
    ("Video removed", "content removed"),
    ("Blocked in your country", "region block"),
    ("Download limit reached", "download limit"),
    ("Email verification required", "email verification"),
    ("Security alert", "security check"),
    ("Invalid credentials", "invalid credentials"),
    ("Server busy", "server error"),
    ("Network error", "network error"),
])
def test_navigate_redirect_wall_round15(make, title, wall):
    page = FakePage(
        "https://example.com/start", title=title,
        goto_url="https://example.com/gate")
    c = make(page)
    res = c.navigate("https://example.com/start")
    assert res.get("wall") == wall, res
    assert res.get("partial") is True, res
    assert res.get("human_required") is True, res


@pytest.mark.parametrize("error,kind", [
    ("net::ERR_HTTP2_INADEQUATE_TRANSPORT_SECURITY",
     "certificate"),
    ("net::ERR_DNS_TIMED_OUT", "dns failure"),
    ("net::ERR_DNS_MALFORMED_RESPONSE", "dns failure"),
    ("net::ERR_CONNECTION_ABORTED", "connection aborted"),
    ("net::ERR_CONNECTION_FAILED", "connection failed"),
    ("net::ERR_SOCKET_NOT_CONNECTED",
     "socket not connected"),
    ("net::ERR_NETWORK_IO_SUSPENDED", "network suspended"),
    ("net::ERR_ADDRESS_INVALID", "invalid address"),
    ("net::ERR_BLOCKED_BY_ADMINISTRATOR",
     "blocked by administrator"),
    ("net::ERR_UNSAFE_REDIRECT", "unsafe redirect"),
    ("net::ERR_TOO_MANY_RETRIES", "too many retries"),
    ("net::ERR_INVALID_RESPONSE", "invalid response"),
    ("net::ERR_INVALID_CHUNKED_ENCODING",
     "incomplete response"),
    ("net::ERR_CONTENT_DECODING_FAILED",
     "content decoding failed"),
    ("net::ERR_HTTP2_PING_FAILED", "protocol error"),
    ("net::ERR_QUIC_HANDSHAKE_FAILED", "protocol error"),
    ("net::ERR_FAILED", "request failed"),
    ("net::ERR_UNEXPECTED", "unexpected error"),
    ("net::ERR_NOT_IMPLEMENTED", "not implemented"),
    ("net::ERR_INSUFFICIENT_RESOURCES",
     "insufficient resources"),
    ("net::ERR_OUT_OF_MEMORY", "out of memory"),
    ("net::ERR_FILE_TOO_BIG", "file too big"),
    ("net::ERR_FILE_VIRUS_INFECTED", "virus infected"),
    ("net::ERR_FILE_ACCESS_DENIED", "access denied"),
    ("net::ERR_UPLOAD_FILE_CHANGED", "upload file changed"),
    ("net::ERR_PROXY_AUTH_REQUESTED",
     "proxy authentication"),
    ("net::ERR_MANDATORY_PROXY_CONFIGURATION_FAILED",
     "proxy failure"),
    ("net::ERR_MALWARE_DETECTED", "dangerous site"),
    ("net::ERR_PHISHING_DETECTED", "dangerous site"),
    ("net::ERR_RESPONSE_HEADERS_MULTIPLE_LOCATION",
     "invalid response"),
])
def test_navigate_error_kind_round15(make, error, kind):
    page = FakePage("https://example.com/",
                    goto_error=error)
    c = make(page)
    res = c.navigate("https://example.com/")
    assert res["ok"] is False, res
    assert res.get("failure_kind") == kind, res
    assert res.get("landed_unknown") is True, res
    assert res.get("do_not_retry") is True, res


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "vbscript:x",
    "data:text/html,hi", "file:///etc/passwd",
    "chrome://settings", "chrome://extensions",
    "devtools://devtools/inspector.html",
    "view-source:https://example.com", "about:config",
    "edge://settings", "brave://settings",
    "moz-extension://abc/page.html",
    "ms-edge:https://example.com",
    "intent://example.com#Intent;scheme=https;end",
    "market://details?id=x",
    "zoommtg://zoom.us/join?confno=1", "slack://channel",
    "sip:user@example.com", "sms:+1234567890",
    "geo:0,0?q=thane", "bitcoin:bc1qexample",
    "upi://pay?pa=x@bank", "ssh://user@example.com",
    "rdp://example.com", "smb://server/share",
    "ldap://example.com", "git://github.com/x/y",
    "webcal://example.com/cal.ics",
    "blob:https://example.com/id",
])
def test_navigate_scheme_refused_round15(make, url):
    page = FakePage("https://example.com/")
    c = make(page)
    res = c.navigate(url)
    assert res["ok"] is False, res
    assert page.goto_calls == [], res


@pytest.mark.parametrize("url", [
    "about:preferences", "about:profiles",
    "about:debugging", "about:support", "about:memory",
    "about:processes", "about:networking", "about:home",
    "about:newtab", "about:srcdoc", "tor://settings",
    "waterfox://settings", "librewolf://settings",
    "floorp://settings", "zen://settings",
    "dia://settings",
    "filesystem:https://example.com/temporary/file",
    "jar:file:///tmp/x.jar!/index.html",
    "resource://gre/res/html.css",
])
def test_tab_internal_identity_round15(make, url):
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


def test_tab_blank_and_duplicate_title_round15(make):
    mine = FakePage("https://a.example/", title="Same")
    blank = FakePage("about:blank", title="")
    dup = FakePage("https://b.example/", title="Same")
    c = make(mine, FakeContext([mine, blank, dup]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is False, tabs
    assert tabs[0]["own_tab"] is True, tabs
    # Duplicate titles never merge identity: the other
    # same-title tab is not ours until explicit switch.
    assert tabs[2]["own_tab"] is False, tabs
    assert tabs[2]["active"] is False, tabs
    res = c.switch_tab(2)
    assert res.get("own_tab") is False, res

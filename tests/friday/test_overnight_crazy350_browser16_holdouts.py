"""crazy350 browser round16 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 8-15: another named-site search-scope
registry (electronics/tickets/travel/streaming/learning/dev/
jobs/property/auto/finance, EN/HI/MR/Devanagari, never silent
Google), ek-aur/tab-first nav orders, bookmark-madhe-taka,
history/downloads/bookmarks browser-ki/ke/che orders, zoom/
address-bar focus orders, pdf/find-karo find, wala-tab and
compound gated-tail identity, profile/incognito/extension/
permission declines, search-box identity, picker (avatar/
theme/font/timezone/time/account/shipping-address) human
lane, premium/expired/locked/blocked/OTP/age/identity walls
with article neighbours, press superset and ctrl+digit
superset chords, health/finance/identity secret URL keys,
server-template download traps with fake-bank/payment/reward
costumes, certificate/id-card upload identity, redirect
landings, executor error kinds, refused app schemes, and
about:*/extension internal tab schemes.  Real Chrome
Profile 1 own-tab is the default; adopting a pre-existing
tab is explicit only, CAPTCHA stays human, and EN
open-site-in-a-new-tab stays honest no-plan (crazy314).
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
    ("reliancedigital var laptop shodh",
     "reliancedigital.in", "laptop"),
    ("laptop reliancedigital var shodh",
     "reliancedigital.in", "laptop"),
    ("vijaysales var tv shodh", "vijaysales.com", "tv"),
    ("bookmyshow var movie shodh", "bookmyshow.com",
     "movie"),
    ("yatra var flight shodh", "yatra.com", "flight"),
    ("abhibus var bus shodh", "abhibus.com", "bus"),
    ("voot var show shodh", "voot.com", "show"),
    ("altbalaji var series shodh", "altbalaji.com",
     "series"),
    ("vedantu var algebra shodh", "vedantu.com",
     "algebra"),
    ("toppr var maths shodh", "toppr.com", "maths"),
    ("w3schools var python shodh", "w3schools.com",
     "python"),
    ("geeksforgeeks var arrays shodh",
     "geeksforgeeks.org", "arrays"),
    ("codeforces var practice shodh", "codeforces.com",
     "practice"),
    ("codewars var kata shodh", "codewars.com", "kata"),
    ("replit var project shodh", "replit.com", "project"),
    ("codepen var pen shodh", "codepen.io", "pen"),
    ("substack var newsletter shodh", "substack.com",
     "newsletter"),
    ("glassdoor var jobs shodh", "glassdoor", "jobs"),
    ("foundit var jobs shodh", "foundit.in", "jobs"),
    ("shine var jobs shodh", "shine.com", "jobs"),
    ("timesjobs var jobs shodh", "timesjobs.com", "jobs"),
    ("freshersworld var jobs shodh",
     "freshersworld.com", "jobs"),
    ("magicbricks var flat shodh", "magicbricks.com",
     "flat"),
    ("housing var flat shodh", "housing.com", "flat"),
    ("99acres var flat shodh", "99acres.com", "flat"),
    ("squareyards var flat shodh", "squareyards.com",
     "flat"),
    ("cars24 var car shodh", "cars24.com", "car"),
    ("spinny var car shodh", "spinny.com", "car"),
    ("droom var bike shodh", "droom.in", "bike"),
    ("bikewale var bike shodh", "bikewale.com", "bike"),
    ("zigwheels var car shodh", "zigwheels.com", "car"),
    ("policybazaar var insurance shodh",
     "policybazaar.com", "insurance"),
    ("paisabazaar var loan shodh", "paisabazaar.com",
     "loan"),
    ("bankbazaar var loan shodh", "bankbazaar.com",
     "loan"),
    ("cleartax var itr shodh", "cleartax.in", "itr"),
    ("reliancedigital madhe laptop shodh",
     "reliancedigital.in", "laptop"),
    ("vijaysales madhe tv shodh", "vijaysales.com", "tv"),
    ("reliancedigital par laptop khojo",
     "reliancedigital.in", "laptop"),
    ("vijaysales par tv khojo", "vijaysales.com", "tv"),
    ("search reliancedigital for laptop",
     "reliancedigital.in", "laptop"),
    ("search laptop on reliancedigital",
     "reliancedigital.in", "laptop"),
    ("search vijaysales for tv", "vijaysales.com", "tv"),
    ("search tv on vijaysales", "vijaysales.com", "tv"),
    ("विजयसेल्स वर tv शोध", "vijaysales.com", "tv"),
    ("बुकमायशो वर movie शोध", "bookmyshow.com", "movie"),
])
def test_planner_search_scope_round16(text, host, needle):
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
    ("ek aur tab ughad", "ctrl+t"),
    ("ek aur tab kholo", "ctrl+t"),
    ("aur tab kholo", "ctrl+t"),
    ("tab aur ek kholo", "ctrl+t"),
    ("ek aur window kholo", "ctrl+n"),
    ("window aur ek kholo", "ctrl+n"),
    ("tab navin kholo", "ctrl+t"),
    ("tab navin ughad", "ctrl+t"),
    ("nayi tab kholo", "ctrl+t"),
    ("nayi tab ughad", "ctrl+t"),
    ("tab reload kar do", "f5"),
    ("page reload kar do", "f5"),
    ("reload karo tab ko", "f5"),
    ("page ko reload karo", "f5"),
    ("refresh karo tab ko", "f5"),
    ("history kholo browser ki", "ctrl+h"),
    ("history ughad browser ki", "ctrl+h"),
    ("history dakhav browser chi", "ctrl+h"),
    ("downloads kholo browser ke", "ctrl+j"),
    ("downloads kholo browser che", "ctrl+j"),
    ("bookmarks kholo browser ke", "ctrl+shift+o"),
    ("bookmarks kholo browser che", "ctrl+shift+o"),
    ("find bar ughad page var", "ctrl+f"),
    ("find bar dakhav page var", "ctrl+f"),
    ("zoom vadhav page var", "ctrl+="),
    ("zoom vadhav page cha", "ctrl+="),
    ("zoom kami kar page var", "ctrl+-"),
    ("zoom kami kar page cha", "ctrl+-"),
    ("zoom badhao page par", "ctrl+="),
    ("zoom badhao page ka", "ctrl+="),
    ("zoom ghatao page par", "ctrl+-"),
    ("zoom ghatao page ka", "ctrl+-"),
    ("address bar focus kar", "ctrl+l"),
    ("url bar focus karo", "ctrl+l"),
    ("omnibox focus karo", "ctrl+l"),
    ("bookmark madhe page taka", "ctrl+d"),
    ("page bookmark madhe taka", "ctrl+d"),
    ("page la bookmark madhe taka", "ctrl+d"),
    ("agla match dakhav", "ctrl+g"),
    ("pichla match dakhav", "ctrl+shift+g"),
    ("next wala match dakhav", "ctrl+g"),
    ("previous wala match dakhav", "ctrl+shift+g"),
    ("mage jaa page var", "alt+left"),
    ("pudhe jaa page var", "alt+right"),
    ("peeche jao page par", "alt+left"),
    ("aage jao page par", "alt+right"),
    ("back jao page par", "alt+left"),
    ("forward jao page par", "alt+right"),
    ("band kar tab", "ctrl+w"),
    ("band karo tab", "ctrl+w"),
    ("close karo tab", "ctrl+w"),
])
def test_planner_tab_window_nav_round16(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "pdf madhe shoes shodh",
    "shoes pdf madhe shodh",
    "shoes find karo page par",
    "page par shoes find karo",
    "shoes document var shodh",
])
def test_planner_find_round16(text):
    steps = _plan(text)
    assert _keys(text) == ["ctrl+f", "enter"], (text, steps)
    assert [s.text for s in steps
            if s.action == "type"] == ["shoes"], steps


# ---------------- inert: identity / surfaces / frames
@pytest.mark.parametrize("text", [
    # Nth/left/right/duplicate-title tab identity.
    "tab number paach ughad",
    "paach number cha tab ughad",
    "tab 5 var ja",
    "left side cha tab band kar",
    "right side cha tab band kar",
    "gmail wala tab ughad",
    "youtube wala tab ughad",
    "same navacha tab band kar",
    "tab la dusrya window madhe taka",
    "tab group banav",
    # Profile/incognito/guest container identity.
    "work profile madhe gmail kholo",
    "dusra profile madhe youtube ughad",
    "profile badal chrome cha",
    "incognito madhe gmail kholo",
    "private tab kholo gmail sathi",
    "private window ughad",
    "gupt window kholo",
    "guest window madhe youtube kholo",
    # Extension/settings/permission identity.
    "adblock extension band kar",
    "extension chi settings ughad",
    "extension pin kar toolbar var",
    "camera permission allow kar site la",
    "microphone permission allow kar",
    "location permission allow kar",
    "notifications allow kar site che",
    "cookies allow kar site che",
    "site cha data clear kar",
    "permissions reset kar site che",
    "font size badal browser cha",
    "language badal browser chi",
    "theme badal chrome cha",
    "shortcut banav page cha desktop var",
    "page la app mhanun install kar",
    # Zoom/print/save/bookmark/history/download scope.
    "zoom 75 percent set kar",
    "zoom 200 percent kar",
    "page print kar",
    "print madhe color set kar",
    "page save kar mhtml madhe",
    "bookmark folder banav",
    "history madhun sagle kadh",
    "downloads madhun sagli file delete kar",
    "bookmark nav badal",
    # Reported/conditional/past/question/negation.
    "tyane sangitle tab band kar",
    "jar vel asel tar history kholo",
    "kal mi zoom in kela hota",
    "bookmark karaycha hota page",
    "kadachit history kholo",
    "downloads kholu ka",
    "zoom out karu ka page var",
    "zoom out karu nako",
    "history mat ughado",
    "downloads mat kholo",
    "bookmark mat kar page la",
    "find bar band karu nako",
    # Compound gated tails / secret scope.
    "history kholo ani cache clear karo",
    "new tab kholo ani cache clear karo",
    "zoom in kar ani history clear kar",
    "search shoes on reliancedigital and clear history",
    "reliancedigital var otp 123456 shodh",
    "vijaysales var password hunter2 shodh",
    # Search-box (not address-bar) identity.
    "search bar madhe shoes type karo",
    "website search box madhe shoes taka",
    "google cha search bar madhe shoes liha",
    # Picker/login/CAPTCHA human lane, generic sign-in.
    "file picker madhun photo nivad",
    "gallery madhun photo select kar",
    "captcha taka page var",
    "otp liha login sathi",
    "sign in karo",
    "login karo",
    # EN open-site-in-new-tab stays honest no-plan.
    "open reliancedigital in a new tab",
    "open vijaysales in a new tab",
])
def test_planner_browser_inert_round16(text):
    assert _plan(text) == [], (text, _plan(text))


def test_planner_neighbours_round16():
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
    ("Choose avatar?", "Avatar picker",
     ["Select", "Cancel"], "choose avatar"),
    ("Choose theme?", "Theme picker",
     ["Apply", "Cancel"], "choose theme"),
    ("Choose font?", "Font picker",
     ["Select", "Cancel"], "choose font"),
    ("Choose timezone?", "Timezone picker",
     ["Select", "Cancel"], "choose timezone"),
    ("Choose time?", "Time picker",
     ["Select", "Cancel"], "choose time"),
    ("Choose account?", "Account picker",
     ["Select", "Cancel"], "choose account"),
    ("Select shipping address?", "Address picker",
     ["Select", "Cancel"], "choose address"),
])
def test_dialog_picker_human_round16(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    # Step-back neighbours: the commit was never asked for.
    ("Choose avatar?", "Avatar picker",
     ["Select", "Cancel"], "open site", "cancel"),
    ("Choose theme?", "Theme picker",
     ["Apply", "Cancel"], "open site", "cancel"),
    ("Choose font?", "Font picker",
     ["Select", "Cancel"], "open site", "cancel"),
    ("Choose timezone?", "Timezone picker",
     ["Select", "Cancel"], "open site", "cancel"),
    ("Choose account?", "Account picker",
     ["Select", "Cancel"], "open site", "cancel"),
])
def test_dialog_stepback_neighbours_round16(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == button, d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("Premium required", "paywall"),
    ("Upgrade to premium", "paywall"),
    ("Plan expired", "subscription expired"),
    ("Membership expired", "subscription expired"),
    ("Profile locked", "private content"),
    ("This video is unavailable", "content unavailable"),
    ("Enter OTP", "verification code"),
    ("Login expired", "login"),
    ("Forbidden", "access denied"),
    ("Permission denied", "access denied"),
    ("Bandwidth limit exceeded", "quota exceeded"),
    ("Connection reset", "connection reset"),
    ("Host unreachable", "address unreachable"),
    ("Name not resolved", "dns failure"),
    ("Privacy error", "certificate"),
    ("Video blocked", "content blocked"),
    ("Content blocked", "content blocked"),
    ("Download expired", "link expired"),
    ("Reset your password", "password reset"),
    ("Age verification required", "age gate"),
    ("Identity verification required",
     "identity verification"),
    ("Document verification required",
     "identity verification"),
])
def test_wall_kind_round16_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "How paywalls work",
    "Session expired message examples",
    "Bot detected false positives",
    "Premium required feature design",
    "Plan expired email examples",
    "Forbidden city guide",
    "Privacy error explained",
    "Video blocked appeal guide",
    "Download expired link guide",
    "Enter OTP screen design",
])
def test_wall_benign_neighbours_round16(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+alt+shift+p", "ctrl+alt+shift+s",
    "ctrl+alt+shift+o", "ctrl+alt+shift+n",
    "ctrl+alt+shift+tab", "ctrl+alt+shift+printscreen",
    "ctrl+alt+shift+f4",
    "alt+shift+p", "alt+shift+s", "alt+shift+o",
    "alt+shift+n", "alt+shift+delete",
    "alt+shift+backspace", "alt+shift+escape",
    # ctrl+digit supersets: the digit tab key is ordinary
    # bare, an extra modifier leaves the proven surface.
    "ctrl+alt+1", "ctrl+shift+1", "alt+1",
    "ctrl+alt+9", "ctrl+shift+9",
])
def test_press_gated_chords_round16(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+2", "ctrl+3", "ctrl+8", "f6", "alt+d",
    "ctrl+e", "ctrl+k", "ctrl+shift+b", "ctrl+shift+o",
    "ctrl+pageup", "ctrl+pagedown", "home", "end",
    "pageup", "pagedown", "space", "shift+space",
    "ctrl+left", "ctrl+right",
])
def test_press_ordinary_chords_round16(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?sleep_hours=SECRET123",
     "SECRET123"),
    ("https://example.com/?step_count=SECRET123",
     "SECRET123"),
    ("https://example.com/?calorie_intake=SECRET123",
     "SECRET123"),
    ("https://example.com/?protein_intake=SECRET123",
     "SECRET123"),
    ("https://example.com/?water_intake=SECRET123",
     "SECRET123"),
    ("https://example.com/?mood_score=SECRET123",
     "SECRET123"),
    ("https://example.com/?stress_level=SECRET123",
     "SECRET123"),
    ("https://example.com/?anxiety_score=SECRET123",
     "SECRET123"),
    ("https://example.com/?depression_score=SECRET123",
     "SECRET123"),
    ("https://example.com/?doctor_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?hospital_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?prescription_id=SECRET123",
     "SECRET123"),
    ("https://example.com/?lab_report=SECRET123",
     "SECRET123"),
    ("https://example.com/?xray_report=SECRET123",
     "SECRET123"),
    ("https://example.com/?mri_report=SECRET123",
     "SECRET123"),
    ("https://example.com/?emi_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?driving_license_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?water_bill=SECRET123",
     "SECRET123"),
    ("https://example.com/?land_record=SECRET123",
     "SECRET123"),
    ("https://example.com/?survey_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?plot_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?room_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?seat_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?ticket_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?order_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?payment_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?transaction_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?refund_amount=SECRET123",
     "SECRET123"),
    ("https://example.com/?branch_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?sibling_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?grade_point=SECRET123",
     "SECRET123"),
    ("https://example.com/?attendance_percent=SECRET123",
     "SECRET123"),
    ("https://example.com/?occupation_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?job_title=SECRET123",
     "SECRET123"),
    ("https://example.com/?company_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?shift_timing=SECRET123",
     "SECRET123"),
    ("https://example.com/?attendance_record=SECRET123",
     "SECRET123"),
])
def test_secret_url_redacted_round16(url, secret):
    out = _redact_url(url)
    assert secret not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/?color=red&size=large&brand=nike",
    "https://example.com/?category=shoes&price_max=2000",
    "https://example.com/search?q=laptop&sort=rating",
])
def test_secret_url_identity_kept_round16(url):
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
    # Server-template script traps.
    "file.erb", "file.ejs", "file.hbs", "file.mustache",
    "file.njk", "file.liquid", "file.razor",
    "file.cshtml", "file.vbhtml", "file.twig",
    "file.jinja", "file.jinja2",
    # Fake-bank/payment/reward costumes.
    "sbi_alert.apk", "hdfc_kyc.apk", "icici_update.apk",
    "paytm_kyc.apk", "phonepe_update.apk",
    "gpay_update.apk", "whatsapp_gold.apk",
    "telegram_premium.apk", "instagram_followers.apk",
    "free_recharge.apk", "lottery_winner.apk",
])
def test_download_traps_round16(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if not name.startswith("file."):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "invoice.pdf", "menu.pdf", "greeting_card.pdf",
    "business_card.pdf", "photo.webp", "song.mp3",
    "notes.txt", "logo.png",
])
def test_download_clean_neighbours_round16(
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
    "/tmp/ration_card.pdf",
    "/tmp/school_id.jpg",
    "/tmp/college_id.jpg",
    "/tmp/employee_id.jpg",
    "/tmp/cancelled_cheque.pdf",
    "/tmp/bank_cheque.jpg",
    "/tmp/salary_certificate.pdf",
    "/tmp/experience_letter.pdf",
    "/tmp/degree_certificate.pdf",
    "/tmp/transfer_certificate.pdf",
    "/tmp/leaving_certificate.pdf",
    "/tmp/bonafide_certificate.pdf",
    "/tmp/domicile_certificate.pdf",
    "/tmp/character_certificate.pdf",
    "/tmp/migration_certificate.pdf",
    "/tmp/registration_certificate.pdf",
    "/tmp/vaccination_certificate.pdf",
    "/tmp/disability_certificate.pdf",
    "/tmp/credit_card_statement.pdf",
    "/tmp/debit_card.jpg",
    "/tmp/credit_card.jpg",
    "/tmp/atm_card.jpg",
])
def test_upload_credential_identity_round16(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.uploaded is None


@pytest.mark.parametrize("path", [
    "/tmp/menu_card.pdf", "/tmp/greeting_card.pdf",
    "/tmp/business_card.pdf", "/tmp/logo.png",
    "/tmp/manual.pdf", "/tmp/cat.jpg",
])
def test_upload_clean_neighbours_round16(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert not res.get("human_required"), res


# ---------------- redirect / recovery / tab identity
@pytest.mark.parametrize("title,wall", [
    ("Premium required", "paywall"),
    ("Plan expired", "subscription expired"),
    ("Profile locked", "private content"),
    ("Enter OTP", "verification code"),
    ("Forbidden", "access denied"),
    ("Privacy error", "certificate"),
    ("Video blocked", "content blocked"),
    ("Age verification required", "age gate"),
])
def test_navigate_redirect_wall_round16(make, title, wall):
    page = FakePage(
        "https://example.com/start", title=title,
        goto_url="https://example.com/gate")
    c = make(page)
    res = c.navigate("https://example.com/start")
    assert res.get("wall") == wall, res
    assert res.get("partial") is True, res
    assert res.get("human_required") is True, res


@pytest.mark.parametrize("error,kind", [
    ("net::ERR_HTTP2_STREAM_ERROR", "protocol error"),
    ("net::ERR_HTTP2_FRAME_SIZE_ERROR", "protocol error"),
    ("net::ERR_HTTP2_COMPRESSION_ERROR",
     "protocol error"),
    ("net::ERR_QUIC_TOO_MANY_RTOS", "protocol error"),
    ("net::ERR_WS_PROTOCOL_ERROR", "protocol error"),
    ("net::ERR_HTTP_RESPONSE_CODE_FAILURE", "http error"),
    ("net::ERR_NON_UNIQUE_NAME", "name conflict"),
    ("net::ERR_WS_THROTTLE_QUEUE_TOO_LARGE",
     "websocket throttle"),
    ("net::ERR_PRECONNECT_MAX_SOCKET_LIMIT",
     "socket limit"),
    ("net::ERR_CLIENT_AUTH_CERT_TYPE_UNSUPPORTED",
     "certificate"),
    ("net::ERR_ORIGIN_BOUND_CERT_GENERATION_TYPE_MISMATCH",
     "certificate"),
    ("net::ERR_WS_UPGRADE", "websocket upgrade"),
    ("net::ERR_READ_PENDING", "pending"),
    ("net::ERR_WRITE_PENDING", "pending"),
    ("net::ERR_CACHE_READ_FAILURE", "cache error"),
    ("net::ERR_CACHE_WRITE_FAILURE", "cache error"),
    ("net::ERR_CACHE_OPERATION_NOT_SUPPORTED",
     "cache error"),
    ("net::ERR_CACHE_OPEN_FAILURE", "cache error"),
    ("net::ERR_CACHE_CREATE_FAILURE", "cache error"),
    ("net::ERR_CACHE_RACE", "cache error"),
    ("net::ERR_CACHE_LOCK_TIMEOUT", "cache error"),
    ("net::ERR_CACHE_AUTH_FAILURE", "cache error"),
])
def test_navigate_error_kind_round16(make, error, kind):
    page = FakePage("https://example.com/",
                    goto_error=error)
    c = make(page)
    res = c.navigate("https://example.com/")
    assert res["ok"] is False, res
    assert res.get("failure_kind") == kind, res
    assert res.get("landed_unknown") is True, res
    assert res.get("do_not_retry") is True, res


@pytest.mark.parametrize("url", [
    "tel:+1234567890", "callto:user", "skype:user",
    "facetime:user@example.com",
    "whatsapp://send?text=hi", "tg://resolve?domain=x",
    "signal://chat", "viber://chat", "paytmmp://pay",
    "phonepe://pay", "gpay://pay", "bhim://pay",
    "swiggy://order", "zomato://order", "ola://ride",
    "uber://ride",
])
def test_navigate_scheme_refused_round16(make, url):
    page = FakePage("https://example.com/")
    c = make(page)
    res = c.navigate(url)
    assert res["ok"] is False, res
    assert page.goto_calls == [], res


@pytest.mark.parametrize("url", [
    "about:logins", "about:passwords",
    "about:privatebrowsing", "about:sessionrestore",
    "about:robots", "about:cache", "about:crashes",
    "about:telemetry",
    "safari-extension://abc/page.html",
    "edge-extension://abc/page.html",
    "opera-extension://abc/page.html",
    "vivaldi-extension://abc/page.html",
    "arc-extension://abc/page.html",
    "brave-extension://abc/page.html",
    "extension://abc/page.html",
])
def test_tab_internal_identity_round16(make, url):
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


def test_tab_blank_and_duplicate_title_round16(make):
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

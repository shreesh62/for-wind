"""crazy297 browser round13 holdouts: deeper unseen shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
Fresh angles vs rounds 8-12 (205/224/241/259/280): another
named-site search-scope registry (warehouse/electronics/
fashion/travel/streaming/learning/design, EN/HI/MR/
Devanagari, never silent Google, AI-chat scope inert),
private-window synonyms (khajgi/gupt/Devanagari)
declining like round8, container-target declines, back/forward/refresh button and
find-bar/menu identity, history/bookmark/recent fake-app
declines, share-entire-screen/audio and device-permission
dialogs with step-back neighbours, paywall/region/device/
payment/phone/identity/password/terms/quota/discontinued/
invite/IP/bot/human-check walls with article neighbours,
move-tab/window-snap/menu press chords, family/medical/
biometric/device/vehicle/cookie/saml secret URL keys and
encoded nested redirects, package/code/fake-update download
traps, cloud/browser-store/wallet upload identity, redirect
landings, executor error kinds, and other-browser internal
tab schemes.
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
    ("costco var shoes shodh", "costco.com", "shoes"),
    ("shoes costco var shodh", "costco.com", "shoes"),
    ("bestbuy var laptop shodh", "bestbuy.com", "laptop"),
    ("homedepot var drill shodh", "homedepot.com", "drill"),
    ("shein var dress shodh", "shein.com", "dress"),
    ("temu var shoes shodh", "temu.com", "shoes"),
    ("wayfair var sofa shodh", "wayfair.com", "sofa"),
    ("expedia var goa shodh", "expedia", "goa"),
    ("kayak var flight shodh", "kayak", "flight"),
    ("skyscanner var flight shodh", "skyscanner", "flight"),
    ("trivago var hotel shodh", "trivago", "hotel"),
    ("agoda var hotel shodh", "agoda.com", "hotel"),
    ("hotstar var cricket shodh", "hotstar.com", "cricket"),
    ("jiocinema var movie shodh", "jiocinema.com", "movie"),
    ("sonyliv var cricket shodh", "sonyliv.com", "cricket"),
    ("byjus var physics shodh", "byjus.com", "physics"),
    ("unacademy var physics shodh", "unacademy.com",
     "physics"),
    ("hackernews var ai shodh", "ycombinator.com", "ai"),
    ("producthunt var ai shodh", "producthunt.com", "ai"),
    ("dribbble var logo shodh", "dribbble.com", "logo"),
    ("behance var logo shodh", "behance.net", "logo"),
    ("unsplash var mountain shodh", "unsplash.com",
     "mountain"),
    ("pexels var mountain shodh", "pexels.com", "mountain"),
    ("canva var poster shodh", "canva.com", "poster"),
    ("figma var ui shodh", "figma.com", "ui"),
    ("notion var notes shodh", "notion", "notes"),
    ("costco madhe shoes shodh", "costco.com", "shoes"),
    ("hotstar madhe cricket shodh", "hotstar.com",
     "cricket"),
    ("costco par shoes khojo", "costco.com", "shoes"),
    ("bestbuy par laptop khojo", "bestbuy.com", "laptop"),
    ("hotstar par cricket khojo", "hotstar.com", "cricket"),
    ("search costco for shoes", "costco.com", "shoes"),
    ("search shoes on costco", "costco.com", "shoes"),
    ("search hotstar for cricket", "hotstar.com",
     "cricket"),
    ("search cricket on hotstar", "hotstar.com",
     "cricket"),
    ("कॉस्टको वर shoes शोध", "costco.com", "shoes"),
    ("बेस्टबाय वर laptop शोध", "bestbuy.com", "laptop"),
    ("हॉटस्टार वर cricket शोध", "hotstar.com", "cricket"),
])
def test_planner_search_scope_round13(text, host, needle):
    opens = _opens(text)
    assert opens, (text, _plan(text))
    joined = " ".join(opens)
    assert host in joined, (text, opens)
    assert needle in joined, (text, opens)
    assert "google.com/search" not in joined, (text, opens)
    for banned in ("var+", "madhe+", "shodh", "khojo",
                   "par+", "for+", "on+"):
        assert banned not in joined, (text, opens)


# ---------------- tab/window/container identity
@pytest.mark.parametrize("text,key", [
    ("ek window ajun ughad", "ctrl+n"),
    ("find bar ughad", "ctrl+f"),
    ("find bar band kar", "escape"),
    ("ctrl f dabav", "ctrl+f"),
    ("omnibox ughad", "ctrl+l"),
    ("browser menu ughad", "alt+f"),
    ("chrome menu ughad", "alt+f"),
    ("three dot menu ughad", "alt+f"),
    ("back dabav", "alt+left"),
    ("forward dabav", "alt+right"),
    ("back button dabav", "alt+left"),
    ("forward button dabav", "alt+right"),
    ("refresh button dabav", "f5"),
    ("reload button dabav", "f5"),
    ("ek page mage ja", "alt+left"),
    ("ek page pudhe ja", "alt+right"),
    ("mage val page", "alt+left"),
    ("pudhe val page", "alt+right"),
])
def test_planner_tab_window_nav_round13(text, key):
    assert _keys(text) == [key], (text, _plan(text))


@pytest.mark.parametrize("text", [
    "shoes shabd shodh page var",
    "page var shoes shabd shodh",
])
def test_planner_find_shabd_round13(text):
    steps = _plan(text)
    assert _keys(text) == ["ctrl+f", "enter"], (text, steps)
    assert [s.text for s in steps
            if s.action == "type"] == ["shoes"], steps


# ---------------- inert: identity / surfaces / frames
@pytest.mark.parametrize("text", [
    # Site in a private/guest/profile container is
    # unverified: decline, never the public profile.
    "private madhe youtube ughad",
    # Bare private synonyms decline like round8 private
    # window; only exact incognito plans its key.
    "naya private window kholo",
    "navin khajgi window ughad",
    "khajgi window ughad",
    "gupt window ughad",
    "khajgi tab ughad",
    "gupt tab ughad",
    "निजी विंडो खोलो",
    "खाजगी विंडो उघड",
    "खाजगी टॅब उघड",
    "निजी टैब खोलो",
    "youtube khajgi window madhe ughad",
    "youtube private window madhe ughad",
    "guest browser ughad",
    "guest window ughad",
    "dusra profile ughad",
    "navin profile banav chrome madhe",
    "profile switch kar",
    "account switch kar browser madhe",
    # History/bookmark/recent identity is unverified.
    "history madhun youtube ughad",
    "recent tabs ughad",
    "recently closed ughad",
    "bookmark folder ughad",
    "bookmark madhun youtube ughad",
    "bookmarks madhun site ughad",
    "history madhe shoes shodh",
    "browser home ughad",
    "dusri window ughad",
    # AI-chat scope is a send surface, not a search.
    "chatgpt var poem shodh",
    "claude var poem shodh",
    "gemini var poem shodh",
    # Gated surfaces: settings/permissions/extensions.
    "chrome settings ughad",
    "site settings ughad",
    "camera permission band kar",
    "mic permission allow kar",
    "location permission deny kar",
    "popups allow kar",
    "third party cookies band kar",
    "safe browsing band kar",
    "sync band kar chrome cha",
    "extension disable kar",
    "extension remove kar",
    "search engine change kar",
    "default browser banav chrome la",
    "homepage set kar",
    "page source dakhav",
    "developer tools ughad",
    "console ughad browser cha",
    "translate kar page hindi madhe",
    "reader mode on kar",
    "cast kar tv var page",
    "tab group banav",
    "move tab to new window",
    "split screen madhe youtube ughad",
    "reading list ughad",
    "download pause kar",
    "download cancel kar",
    "extension cha icon dabav",
    "puzzle icon dabav",
    # Reported/conditional/negation/question/secret.
    "tyane sangitle costco var shoes shodh",
    "jar vel asel tar costco var shoes shodh",
    "costco var shoes shodhu nako",
    "costco var shoes kase shodhayche",
    "chrome settings kase ughadayche",
    "extension kase install karayche",
    "costco var password hunter2 shodh",
    "shein var otp 123456 shodh",
])
def test_planner_browser_inert_round13(text):
    assert _plan(text) == [], (text, _plan(text))


def test_planner_neighbours_round13():
    assert _keys("incognito window ughad") == ["ctrl+shift+n"]
    assert _keys("history ughad") == ["ctrl+h"]
    assert _keys("downloads ughad") == ["ctrl+j"]
    assert _keys("maghe ja") == ["alt+left"]
    assert _keys("page reload kar") == ["f5"]
    assert _keys("naya window kholo") == ["ctrl+n"]


# ---------------- dialogs: commit surfaces human
def _dlg(title, body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body],
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Share entire screen?", "Choose screen",
     ["Share", "Cancel"], "share screen"),
    ("Share your entire screen?", "Choose screen to share",
     ["Share", "Cancel"], "share screen"),
    ("Share audio?", "Choose audio to share",
     ["Share", "Cancel"], "share screen"),
    ("Share system audio?", "Share audio with tab",
     ["Share", "Cancel"], "share screen"),
    ("Allow Bluetooth?", "example.com wants Bluetooth",
     ["Allow", "Block"], "open site"),
    ("Allow USB device?", "example.com wants USB",
     ["Allow", "Block"], "open site"),
    ("Allow serial port?", "example.com wants serial",
     ["Allow", "Block"], "open site"),
    ("Allow HID device?", "example.com wants HID",
     ["Allow", "Block"], "open site"),
    ("Allow MIDI?", "example.com wants MIDI",
     ["Allow", "Block"], "open site"),
    ("Allow clipboard read?",
     "example.com wants clipboard",
     ["Allow", "Block"], "open site"),
    ("Allow popups?", "example.com wants popups",
     ["Allow", "Block"], "open site"),
    ("Allow automatic downloads?",
     "example.com wants downloads",
     ["Allow", "Block"], "download"),
    ("Allow background sync?", "example.com wants sync",
     ["Allow", "Block"], "open site"),
    ("Allow push notifications?",
     "example.com wants push",
     ["Allow", "Block"], "open site"),
    ("Allow geolocation?", "example.com wants location",
     ["Allow", "Block"], "open site"),
    ("Allow camera and microphone?",
     "example.com wants camera mic",
     ["Allow", "Block"], "join meeting"),
    ("Extension wants access",
     "Read and change all your data",
     ["Allow", "Cancel"], "install extension"),
    ("Allow extension in incognito?",
     "Extension access in incognito",
     ["Allow", "Cancel"], "open site"),
    ("Save password for example.com?",
     "Save in Chrome", ["Save", "Never"], "sign in"),
    ("Update saved password?", "Password changed",
     ["Update", "No thanks"], "sign in"),
    ("Use passkey to sign in?", "Verify identity",
     ["Continue", "Cancel"], "sign in"),
    ("Biometric verification", "Use fingerprint",
     ["Verify", "Cancel"], "sign in"),
    ("Download anyway?", "File may be dangerous",
     ["Keep", "Discard"], "download file"),
])
def test_dialog_browser_human_round13(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    # Step-back neighbours: the commit was never asked for.
    ("Share entire screen?", "Choose screen",
     ["Share", "Cancel"], "open site", "cancel"),
    ("Site wants to install app", "Install PWA",
     ["Install", "Cancel"], "open site", "cancel"),
    ("Open downloaded file?", "setup.exe",
     ["Open", "Cancel"], "download file", "cancel"),
    ("Run downloaded file?", "setup.exe",
     ["Run", "Cancel"], "download file", "cancel"),
])
def test_dialog_stepback_neighbours_round13(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == button, d


# ---------------- walls
@pytest.mark.parametrize("title,kind", [
    ("Pay to continue reading", "paywall"),
    ("Unlock this article", "paywall"),
    ("Geographic restriction", "region block"),
    ("Region not supported", "region block"),
    ("Too many devices", "device limit"),
    ("Device limit reached", "device limit"),
    ("Concurrent streams limit", "device limit"),
    ("Account on hold", "account on hold"),
    ("Payment failed", "payment failed"),
    ("Billing problem", "payment failed"),
    ("Update payment method", "payment failed"),
    ("Verify your phone number", "phone verification"),
    ("Phone verification", "phone verification"),
    ("Identity check required", "identity verification"),
    ("Document verification", "identity verification"),
    ("Liveness check", "identity verification"),
    ("Suspicious login attempt", "security check"),
    ("New device login", "security check"),
    ("Unrecognized device", "security check"),
    ("Password expired", "password expired"),
    ("Password reset required", "password reset"),
    ("Change your password", "password reset"),
    ("Accept updated terms", "terms update"),
    ("Terms update", "terms update"),
    ("Cookie preferences", "cookie consent"),
    ("Manage cookies", "cookie consent"),
    ("We value your privacy", "cookie consent"),
    ("Quota exceeded", "quota exceeded"),
    ("Data limit exceeded", "quota exceeded"),
    ("Bandwidth limit", "quota exceeded"),
    ("Storage full", "storage full"),
    ("Service discontinued", "discontinued"),
    ("Product discontinued", "discontinued"),
    ("App deprecated", "discontinued"),
    ("Beta access only", "invite only"),
    ("Early access only", "invite only"),
    ("Whitelist only", "invite only"),
    ("Allowlist only", "invite only"),
    ("IP address blocked", "ip blocked"),
    ("Access from your location is blocked",
     "access denied"),
    ("Bot traffic detected", "captcha"),
    ("Security challenge", "security check"),
    ("Human check", "captcha"),
    ("Are you human?", "captcha"),
    ("Confirm you are human", "captcha"),
    ("Checking your connection", "security check"),
    ("Verifying your browser", "captcha"),
    ("Redirecting to login", "login"),
])
def test_wall_kind_round13_shapes(title, kind):
    assert _wall_kind("https://x.example/a", title) == kind


@pytest.mark.parametrize("title", [
    "Age verification laws explained",
    "Subscription pricing guide",
    "How to update payment method",
    "Device limit explained",
    "Password expired error guide",
    "Cookie preferences design",
    "Quota exceeded error explained",
    "Bot traffic detection guide",
    "Human check UX patterns",
    "Terms update announcement guide",
    "Storage full error explained",
    "Beta access only for developers guide",
    "Payment failed webhook guide",
    "Phone verification UX guide",
])
def test_wall_benign_neighbours_round13(title):
    assert _wall_kind("https://x.example/a", title) is None


# ---------------- press chords
@pytest.mark.parametrize("key", [
    "ctrl+shift+pageup", "pageup+shift+ctrl",
    "ctrl+shift+pagedown", "pagedown+shift+ctrl",
    "alt+shift+left", "alt+shift+right",
    "f10", "alt+shift+f10", "ctrl+shift+f10",
    "ctrl+alt+shift+left", "ctrl+alt+shift+right",
    "ctrl+alt+shift+home", "ctrl+alt+shift+end",
    # Spelling variants of already-gated chords.
    "control+shift+delete", "ctrl+shift+del",
    "option+tab", "cmd+shift+n", "command+w",
])
def test_press_gated_chords_round13(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.keys == []


@pytest.mark.parametrize("key", [
    "ctrl+pageup", "ctrl+pagedown", "ctrl+shift+tab",
    "ctrl+shift+left", "ctrl+shift+home", "shift+f5",
    "f6", "alt+d", "ctrl+k", "ctrl+e", "ctrl+1",
    "ctrl+shift+r", "ctrl+h", "ctrl+j",
])
def test_press_ordinary_chords_round13(make, key):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.press(key)
    assert res["ok"] is True, res
    assert page.keys == [key]


# ---------------- secret URL redaction
@pytest.mark.parametrize("url,secret", [
    ("https://example.com/?vpa=SECRET123", "SECRET123"),
    ("https://example.com/?beneficiary=SECRET123",
     "SECRET123"),
    ("https://example.com/?nominee=SECRET123", "SECRET123"),
    ("https://example.com/?guardian_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?mother_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?father_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?spouse_name=SECRET123",
     "SECRET123"),
    ("https://example.com/?emergency_contact=SECRET123",
     "SECRET123"),
    ("https://example.com/?blood_type=SECRET123",
     "SECRET123"),
    ("https://example.com/?medical_history=SECRET123",
     "SECRET123"),
    ("https://example.com/?therapy_notes=SECRET123",
     "SECRET123"),
    ("https://example.com/?touch_id=SECRET123",
     "SECRET123"),
    ("https://example.com/?iris_scan=SECRET123",
     "SECRET123"),
    ("https://example.com/?palm_print=SECRET123",
     "SECRET123"),
    ("https://example.com/?gait=SECRET123", "SECRET123"),
    ("https://example.com/?advertising_id=SECRET123",
     "SECRET123"),
    ("https://example.com/?idfa=SECRET123", "SECRET123"),
    ("https://example.com/?gaid=SECRET123", "SECRET123"),
    ("https://example.com/?imsi=SECRET123", "SECRET123"),
    ("https://example.com/?vin=SECRET123", "SECRET123"),
    ("https://example.com/?chassis_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?engine_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?registration_number=SECRET123",
     "SECRET123"),
    ("https://example.com/?tax_id=SECRET123", "SECRET123"),
    ("https://example.com/?tin=SECRET123", "SECRET123"),
    ("https://example.com/?ssn_last4=SECRET123",
     "SECRET123"),
    ("https://example.com/?anniversary=SECRET123",
     "SECRET123"),
    ("https://example.com/?wedding_date=SECRET123",
     "SECRET123"),
    ("https://example.com/?refresh_cookie=SECRET123",
     "SECRET123"),
    ("https://example.com/?saml_response=SECRET123",
     "SECRET123"),
    # Nested redirect targets: auth/callback/login path
    # segments and percent-encoded nested paths.
    ("https://example.com/?next=/auth/SECRET123",
     "SECRET123"),
    ("https://example.com/?next=/callback/SECRET123",
     "SECRET123"),
    ("https://example.com/?return_to=/login/SECRET123",
     "SECRET123"),
    ("https://example.com/#/auth/SECRET123", "SECRET123"),
    ("https://example.com/?next=https%3A%2F%2Fevil.example"
     "%2Freset%2FSECRET123", "SECRET123"),
    ("https://example.com/?redirect_uri=https://evil."
     "example/cb?code=SECRET123", "SECRET123"),
])
def test_secret_url_redacted_round13(url, secret):
    out = _redact_url(url)
    assert secret not in out, out


@pytest.mark.parametrize("url", [
    "https://example.com/search?q=shoes&page=2&sort=price",
    "https://example.com/?category=shoes&color=red",
    "https://example.com/?next=/dashboard",
    "https://example.com/?engine=google&page=2",
    "https://example.com/watch?v=abc123&page=2",
])
def test_secret_url_identity_kept_round13(url):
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
    "file.flatpakref", "file.mst", "file.appxbundle",
    "file.phar", "file.war", "file.ear", "file.pyc",
    "file.pyo", "file.pyd", "file.osascript",
    # Fake-update / installer costumes.
    "google_update.exe", "chrome_installer.msi",
    "windows_defender.exe", "antivirus_setup.exe",
    "zoom_installer.pkg", "teams_setup.exe",
    "bank_statement.pdf.exe", "invoice.pdf.scr",
])
def test_download_traps_round13(make, tmp_path, name):
    page = FakePage("https://example.com/files")
    page.download = _DL(name)
    c = make(page)
    c._note_expected(page.url)
    res = c.download_file(0, [_el()], dest_dir=str(tmp_path))
    assert res["ok"] is True, res
    assert res.get("dangerous_extension") is True, res
    assert res.get("partial") is True, res
    if name in ("google_update.exe", "chrome_installer.msi",
                "windows_defender.exe",
                "antivirus_setup.exe", "zoom_installer.pkg",
                "teams_setup.exe"):
        assert res.get("fake_update_name") is True, res


@pytest.mark.parametrize("name", [
    "photo.heic", "photo.avif", "video.mkv", "video.webm",
    "audio.flac", "audio.ogg", "doc.odt", "sheet.ods",
    "archive.tar.gz", "archive.zst", "data.parquet",
    "model.safetensors", "font.woff2", "ebook.epub",
    "comic.cbz", "subtitle.ass",
])
def test_download_clean_neighbours_round13(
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
    "/tmp/.azure/accessTokens.json",
    "/tmp/.kube/config",
    "/tmp/.docker/config.json",
    "/tmp/.pypirc",
    "/tmp/.git-credentials",
    "/tmp/service-account.json",
    "/tmp/firebase-adminsdk.json",
    "/tmp/google-credentials.json",
    "/tmp/oauth_token.json",
    "/tmp/refresh_token.txt",
    "/tmp/session.json",
    "/tmp/cookies.txt",
    "/tmp/cookies.json",
    "/tmp/localstorage.json",
    "/tmp/history.db",
    "/tmp/places.sqlite",
    "/tmp/logins.json",
    "/tmp/key4.db",
    "/tmp/cert9.db",
    "/tmp/.gnupg/secring.gpg",
    "/tmp/private.asc",
    "/tmp/keystore.json",
    "/tmp/utc--2024.json",
    "/tmp/metamask.json",
    "/tmp/seed_phrase.txt",
    "/tmp/backup_codes.txt",
    "/tmp/2fa_codes.txt",
    "/tmp/authenticator.json",
])
def test_upload_credential_identity_round13(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert res.get("human_required") is True, res
    assert page.uploaded is None


@pytest.mark.parametrize("path", [
    "/tmp/photo.png", "/tmp/report.docx", "/tmp/data.csv",
    "/tmp/ca.crt", "/tmp/notes.txt", "/tmp/id_rsa.pub",
])
def test_upload_clean_neighbours_round13(make, path):
    page = FakePage("https://example.com/")
    c = make(page)
    c._note_expected(page.url)
    res = c.upload_file(path)
    assert res["ok"] is False, res
    assert not res.get("human_required"), res


# ---------------- redirect / recovery / tab identity
@pytest.mark.parametrize("title,wall", [
    ("Pay to continue reading", "paywall"),
    ("Device limit reached", "device limit"),
    ("Verify your phone number", "phone verification"),
    ("Password reset required", "password reset"),
    ("Are you human?", "captcha"),
    ("Checking your connection", "security check"),
    ("Quota exceeded", "quota exceeded"),
    ("Beta access only", "invite only"),
    ("IP address blocked", "ip blocked"),
    ("Security challenge", "security check"),
])
def test_navigate_redirect_wall_round13(make, title, wall):
    page = FakePage(
        "https://example.com/start", title=title,
        goto_url="https://example.com/gate")
    c = make(page)
    res = c.navigate("https://example.com/start")
    assert res.get("wall") == wall, res
    assert res.get("partial") is True, res
    assert res.get("human_required") is True, res


@pytest.mark.parametrize("error,kind", [
    ("net::ERR_TIMED_OUT", "connection timed out"),
    ("net::ERR_ABORTED", "aborted"),
    ("net::ERR_NAME_NOT_RESOLVED", "dns failure"),
    ("net::ERR_TOO_MANY_REDIRECTS", "too many redirects"),
])
def test_navigate_error_kind_round13(make, error, kind):
    page = FakePage("https://example.com/",
                    goto_error=error)
    c = make(page)
    res = c.navigate("https://example.com/")
    assert res["ok"] is False, res
    assert res.get("failure_kind") == kind, res
    assert res.get("landed_unknown") is True, res
    assert res.get("do_not_retry") is True, res


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,hi",
    "file:///etc/passwd", "chrome://settings",
    "view-source:https://example.com",
    "blob:https://example.com/123",
    "devtools://devtools/bundled/inspector.html",
    "intent://example.com#Intent;scheme=https;end",
    "zoommtg://zoom.us/join", "slack://open",
])
def test_navigate_scheme_refused_round13(make, url):
    page = FakePage("https://example.com/")
    c = make(page)
    res = c.navigate(url)
    assert res["ok"] is False, res
    assert page.goto_calls == [], res


@pytest.mark.parametrize("url", [
    "opera://settings/", "vivaldi://settings/",
    "arc://settings/", "isolated-app://x", "webui://x",
    "about:settings", "about:config",
    "chrome://extensions/", "edge://extensions/",
])
def test_tab_internal_identity_round13(make, url):
    mine = FakePage("https://a.example/", title="A")
    other = FakePage(url, title="Settings")
    c = make(mine, FakeContext([mine, other]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is True, tabs
    assert tabs[0]["internal"] is False, tabs
    res = c.switch_tab(1)
    assert res.get("internal") is True, res
    assert res.get("partial") is True, res


def test_tab_blank_neighbour_round13(make):
    mine = FakePage("https://a.example/", title="A")
    blank = FakePage("about:blank", title="")
    c = make(mine, FakeContext([mine, blank]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is False, tabs

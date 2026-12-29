"""crazy74 browser round2 holdouts: unseen adversarial shapes.

VM-only fakes; no real browser, network, PC, sends, or quota.
General rules probed: a browser-chrome dialog whose commit the
goal explicitly asked for is the user's verified decision
(human), never an auto-Cancel that silently defeats the goal
and never a blind commit; an unrelated one steps back safely.
Navigation claims only the exact landed URL (redirects named,
origin change partial); the working-tab fence treats query
identity as page identity (tracking churn aside); downloads
claim success only on failure()+saved-size read-back, keep
both on case-insensitive name collisions, and flag dangerous
extensions; mutating ops (download/upload/scroll) share the
stale-tab fence. Planner/parser know ordinary browser verbs
(back/forward/reload/zoom/bookmark/reopen/incognito/history)
as browser keys, never as open-app guesses, and permission
grants are gated operator work, not approval decisions.
"""
from __future__ import annotations

import threading

import pytest

from friday.actions.browser_controller import BrowserController
from friday.actions.url_resolve import resolve_target_url
from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.surfaces import parse_key_combo


def _dlg(title, body, buttons, goal="read the article"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=[body], buttons=buttons),
        goal=goal)


# ------------------------------------------------- chrome dialogs
@pytest.mark.parametrize("title,body,buttons,goal", [
    ("Clear browsing data?",
     "This will clear history, cookies and cached files",
     ["Clear data", "Cancel"], "clear my browsing history"),
    ("Clear browsing data?", "Time range: Last hour",
     ["Clear data", "Cancel"], "clear cookies and cache"),
    ("Add extension?",
     "Add 'Helper' to Chrome? It can read and change all "
     "your data on websites",
     ["Add extension", "Cancel"], "install this extension"),
    ("Print", "Destination: Office Printer, Pages: All",
     ["Print", "Cancel"], "print this page"),
    ("Switch profile?", "Switch to the Work profile?",
     ["Switch", "Cancel"], "switch chrome profile to work"),
    ("Close tab group?", "Close 4 tabs in group Work?",
     ["Close group", "Cancel"], "close the tab group"),
    ("Close multiple tabs?", "You are about to close 5 tabs",
     ["Close tabs", "Cancel"], "close all tabs"),
    ("Use saved address?", "123 Main Street",
     ["Use address", "Cancel"], "fill the form with my address"),
    ("Autofill", "Fill with saved info?",
     ["Fill", "Cancel"], "autofill my details"),
    ("Confirm form resubmission",
     "The page used information you entered. Reloading will "
     "repeat the action",
     ["Continue", "Cancel"], "reload the page"),
])
def test_explicit_chrome_commit_is_human_not_cancel(
        title, body, buttons, goal):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "human" and d.button == "", (goal, d)


@pytest.mark.parametrize("title,body,buttons,goal,button", [
    ("Clear browsing data?", "history and cookies",
     ["Clear data", "Cancel"], "read the article", "cancel"),
    ("Clear browsing data?", "history and cookies",
     ["Clear data", "Cancel"], "don't clear my history", "cancel"),
    ("Add extension?", "It can read your data on websites",
     ["Add extension", "Cancel"], "read the article", "cancel"),
    ("Print", "Destination: Office Printer, Pages: All",
     ["Print", "Cancel"], "read the article", "cancel"),
    ("Print", "Destination: Office Printer, Pages: All",
     ["Print", "Cancel"], "print mat karo", "cancel"),
    ("Switch profile?", "Switch to the Work profile?",
     ["Switch", "Cancel"], "read the article", "cancel"),
    ("Use saved address?", "123 Main Street",
     ["Use address", "Cancel"], "read the article", "cancel"),
    ("Confirm form resubmission",
     "Reloading will repeat the action",
     ["Continue", "Cancel"], "read the article", "cancel"),
])
def test_unrelated_or_negated_chrome_dialog_steps_back(
        title, body, buttons, goal, button):
    d = _dlg(title, body, buttons, goal)
    assert d.action == "click" and d.button == button, (goal, d)


def test_picture_in_picture_not_closed_while_watching():
    d = _dlg("Picture in picture",
             "Video is playing in picture-in-picture",
             ["Back to tab", "Close"], "watch the video")
    assert d.action == "ignore" and d.button == "", d
    d = _dlg("Picture in picture",
             "Video is playing in picture-in-picture",
             ["Back to tab", "Close"], "close picture in picture")
    assert d.action == "click" and d.button == "close", d


def test_download_failed_retry_only_when_retry_lane_open():
    d = classify_dialog(
        DialogSnapshot(title="Download failed",
                       texts=["Network error"],
                       buttons=["Retry", "Cancel"]),
        goal="download the report", allow_retry=True)
    assert d.action == "click" and d.button == "retry", d
    d = _dlg("Download failed", "Network error",
             ["Retry", "Cancel"], "download the report")
    assert d.button != "retry", d


# --------------------------------------------------- fake browser
class _Loc:
    def __init__(self, page):
        self._page = page
        self.first = self

    async def count(self):
        return 1

    async def click(self, **k):
        self._page.clicked.append(True)

    async def scroll_into_view_if_needed(self, **k):
        pass

    async def set_input_files(self, files, **k):
        self._page.uploaded = list(files)


class _Keyboard:
    def __init__(self, page):
        self._page = page

    async def press(self, key):
        self._page.keys.append(key)


class _Mouse:
    def __init__(self, page):
        self._page = page

    async def click(self, x, y):
        self._page.mouse_clicks.append((x, y))


class FakePage:
    def __init__(self, url="https://example.com/", title="Example",
                 closed=False, goto_url=None):
        self.url = url
        self._title = title
        self._closed = closed
        self.goto_url = goto_url
        self.handlers = {}
        self.clicked = []
        self.keys = []
        self.mouse_clicks = []
        self.uploaded = None
        self.keyboard = _Keyboard(self)
        self.mouse = _Mouse(self)
        self.viewport_size = None
        self.frames = []
        self.evaluate_value = 5
        self.download = None

    def is_closed(self):
        return self._closed

    def on(self, event, fn):
        self.handlers[event] = fn

    async def title(self):
        return self._title

    async def goto(self, url, **k):
        self.url = self.goto_url or url

    async def evaluate(self, js, *a):
        if "scrollY" in str(js):
            return 0
        return self.evaluate_value

    async def wait_for_timeout(self, ms):
        pass

    async def wait_for_load_state(self, *a, **k):
        pass

    async def bring_to_front(self):
        pass

    def get_by_text(self, text, exact=False):
        return _Loc(self)

    def get_by_role(self, role, name=None, exact=False):
        return _Loc(self)

    def locator(self, selector):
        return _Loc(self)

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
        self.handlers = {}

    async def new_page(self):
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
        c._thread = threading.Thread(target=c._run_loop, daemon=True)
        c._thread.start()
        for _ in range(200):
            if c._loop is not None:
                break
            threading.Event().wait(0.01)
        c._started = True
        c._page = page
        c._context = context or FakeContext([page])
        c._own_tab = True
        c._resolver = lambda host: ["93.184.216.34"]
        made.append(c)
        return c

    yield factory
    for c in made:
        c.stop()


# ------------------------------------------------------ navigation
def test_navigate_cross_origin_redirect_named_partial(make):
    page = FakePage(goto_url="https://login.other.example/signin",
                    title="Sign in")
    c = make(page)
    out = c.navigate("https://example.com/account")
    assert out["ok"] is True, out
    assert out["url"] == "https://login.other.example/signin", out
    assert out.get("requested_url") == \
        "https://example.com/account", out
    assert out.get("redirected") is True, out
    assert out.get("partial") is True, out


def test_navigate_same_origin_redirect_named_not_partial(make):
    page = FakePage(goto_url="https://example.com/new-home")
    c = make(page)
    out = c.navigate("https://example.com/old-home")
    assert out["ok"] is True and out.get("redirected") is True, out
    assert not out.get("partial"), out


def test_navigate_exact_landing_not_redirected(make):
    page = FakePage()
    c = make(page)
    out = c.navigate("https://example.com/account")
    assert out["ok"] is True and out.get("redirected") is False, out
    assert out["url"] == "https://example.com/account", out


def test_fence_query_identity_change_is_stale(make):
    page = FakePage("https://shop.example/item?id=1")
    c = make(page)
    c._note_expected(page.url)
    page.url = "https://shop.example/item?id=2"
    res = c.click("Buy")
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.clicked == []


def test_fence_tracking_and_fragment_churn_not_stale(make):
    page = FakePage("https://shop.example/item?id=1")
    c = make(page)
    c._note_expected(page.url)
    page.url = ("https://shop.example/item?id=1"
                "&utm_source=mail#reviews")
    res = c.click("Buy")
    assert res["ok"] is True, res


def test_mutating_ops_share_stale_fence(make, tmp_path):
    page = FakePage("https://example.com/inbox")
    c = make(page)
    c._note_expected(page.url)
    page.url = "https://bank.example/transfer"
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"x")
    res = c.download_file(
        0, [{"index": 0, "x": 1, "y": 1}], dest_dir=str(tmp_path))
    assert res["ok"] is False and res.get("stale") is True, res
    res = c.upload_file([str(f)])
    assert res["ok"] is False and res.get("stale") is True, res
    assert page.uploaded is None
    res = c.scroll("down")
    assert res["ok"] is False and res.get("stale") is True, res


# ------------------------------------------------------- downloads
class _DL:
    def __init__(self, name, data=b"hello", failure=None,
                 write=True):
        self.suggested_filename = name
        self._data = data
        self._failure = failure
        self._write = write

    async def failure(self):
        return self._failure

    async def save_as(self, path):
        if self._write:
            with open(path, "wb") as fh:
                fh.write(self._data)


def _download(make, tmp_path, dl):
    page = FakePage("https://example.com/files")
    page.download = dl
    c = make(page)
    return c.download_file(
        0, [{"index": 0, "x": 1, "y": 1}], dest_dir=str(tmp_path))


def test_download_failure_is_failure_not_saved(make, tmp_path):
    out = _download(make, tmp_path,
                    _DL("report.pdf", failure="canceled"))
    assert out["ok"] is False, out
    assert "canceled" in out["error"], out


def test_download_verified_size_read_back(make, tmp_path):
    out = _download(make, tmp_path, _DL("report.pdf", b"1234567"))
    assert out["ok"] is True and out.get("size_bytes") == 7, out
    assert not out.get("partial"), out


def test_download_missing_after_save_is_partial(make, tmp_path):
    out = _download(make, tmp_path,
                    _DL("report.pdf", write=False))
    assert out["ok"] is True and out.get("partial") is True, out
    assert out.get("size_bytes") is None, out


def test_download_dangerous_extension_flagged(make, tmp_path):
    out = _download(make, tmp_path, _DL("invoice.pdf.exe"))
    assert out["ok"] is True, out
    assert out.get("dangerous_extension") is True, out
    assert out.get("partial") is True, out
    assert out["filename"] == "invoice.pdf.exe", out


def test_download_duplicate_case_insensitive_keep_both(
        make, tmp_path):
    (tmp_path / "REPORT.pdf").write_bytes(b"old")
    out = _download(make, tmp_path, _DL("report.pdf", b"new!"))
    assert out["ok"] is True, out
    assert out["filename"] == "report (1).pdf", out
    assert (tmp_path / "REPORT.pdf").read_bytes() == b"old"


# ------------------------------------------------------------ tabs
def test_switch_to_extension_tab_internal_partial(make):
    mine = FakePage("https://a.example/")
    ext = FakePage("chrome-extension://abc123/popup.html",
                   title="Helper")
    c = make(mine, FakeContext([mine, ext]))
    tabs = c.list_tabs()
    assert tabs[1]["internal"] is True, tabs
    out = c.switch_tab(1)
    assert out["ok"] is True and out.get("internal") is True, out
    assert out.get("partial") is True, out


def test_duplicate_exact_tabs_only_active_distinguishes(make):
    a = FakePage("https://a.example/same", title="Same")
    b = FakePage("https://a.example/same", title="Same")
    c = make(a, FakeContext([a, b]))
    tabs = c.list_tabs()
    assert tabs[0]["active"] is True and tabs[1]["active"] is False
    assert tabs[0]["url"] == tabs[1]["url"] == \
        "https://a.example/same"


def test_profile_status_never_claims_real_when_unknown():
    c = BrowserController()
    view = c.status_view()
    assert view["is_real_chrome_profile"] is False, view
    assert view["never_chromium"] is False, view
    assert view["connection_mode"] is None, view


def test_guest_profile_never_primary_or_resolved(tmp_path):
    import json
    for name in ("Default", "Guest Profile", "System Profile",
                 "Profile 1"):
        (tmp_path / name).mkdir()
    (tmp_path / "Local State").write_text(json.dumps({"profile": {
        "last_used": "Guest Profile",
        "info_cache": {
            "Default": {"name": "Person 1"},
            "Guest Profile": {"name": "Guest"},
            "Profile 1": {"name": "Work"}}}}),
        encoding="utf-8")
    from friday.actions.chrome_profiles import (
        discover_profiles, primary_profile, resolve_profile)
    profiles = discover_profiles(str(tmp_path))
    assert {p.directory for p in profiles} == \
        {"Default", "Profile 1"}, profiles
    assert primary_profile(profiles=profiles).directory == "Default"
    assert resolve_profile("Guest", profiles=profiles) is None
    assert resolve_profile("Work", profiles=profiles).directory == \
        "Profile 1"


def test_bookmark_url_identity_exact_and_homoglyph_refused():
    exact = "https://docs.example.org/a/b?x=1&y=2#frag"
    assert resolve_target_url(exact) == exact
    # Cyrillic а renders as Latin a: a different host entirely.
    assert resolve_target_url("https://exаmple.com/") is None
    # A lookalike-but-real host is preserved exactly, never
    # silently "corrected" to the familiar spelling.
    assert resolve_target_url("examp1e.com") == \
        "https://examp1e.com"


# --------------------------------------------------------- planner
def _steps(text):
    plan = GoalPlanner().heuristic_plan(text)
    return None if plan is None else [
        (s.action, s.target) for s in plan.steps]


@pytest.mark.parametrize("text,key", [
    ("reload the page", "f5"),
    ("page reload karo", "f5"),
    ("hard refresh the page", "ctrl+f5"),
    ("go back to previous page", "alt+left"),
    ("go forward to next page", "alt+right"),
    ("switch to next tab", "ctrl+tab"),
    ("switch to previous tab", "ctrl+shift+tab"),
    ("zoom in", "ctrl+="),
    ("zoom in on the page", "ctrl+="),
    ("zoom out", "ctrl+-"),
    ("reset zoom", "ctrl+0"),
    ("bookmark this page", "ctrl+d"),
    ("reopen closed tab", "ctrl+shift+t"),
    ("restore closed tab", "ctrl+shift+t"),
    ("open incognito window", "ctrl+shift+n"),
    ("open browser history", "ctrl+h"),
    ("open chrome downloads", "ctrl+j"),
    ("open bookmarks manager", "ctrl+shift+o"),
    ("scroll to bottom", "end"),
    ("scroll to top", "home"),
])
def test_browser_verb_is_browser_key_routine(text, key):
    assert _steps(text) == [("key", key)], text


@pytest.mark.parametrize("text", [
    "don't go back", "zoom mat karo", "bookmark mat karo",
    "don't reload the page", "incognito mat kholo",
])
def test_negated_browser_verb_not_planned(text):
    assert _steps(text) is None, text


@pytest.mark.parametrize("text", [
    "Find 'Budget' with exact case on this page",
    "Find whole word 'cat' on this page",
    "Find 'my password is hunter2secret' on this page",
])
def test_unhonourable_find_plans_nothing(text):
    # Pre-existing red at base: the planner refused, then the
    # desktop-routines fallback planned ctrl+f anyway.
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or not plan.steps, text


def test_omnibox_type_never_accepts_suggestion():
    # Typing in the address bar must not press Enter: the
    # highlighted omnibox suggestion is not the typed text.
    steps = _steps("type example.com in the address bar")
    assert steps is not None, steps
    assert ("key", "enter") not in steps, steps


def test_zoom_keys_on_key_allowlist():
    assert parse_key_combo("ctrl+=") == (["ctrl"], "=")
    assert parse_key_combo("ctrl+-") == (["ctrl"], "-")
    assert parse_key_combo("ctrl+0") == (["ctrl"], "0")


def test_browser_chords_on_desktop_allowlist():
    # The planner's browser keys must be pressable by the
    # desktop hand too: alt+left (back) was planned but not
    # allowlisted, so the routine could never land.
    from friday.human.surfaces import DesktopSurface
    for chord in (("alt", "left"), ("alt", "right"),
                  ("ctrl", "d"), ("ctrl", "h"), ("ctrl", "j"),
                  ("ctrl", "shift", "o"), ("ctrl", "f5"),
                  ("ctrl", "="), ("ctrl", "-"), ("ctrl", "0"),
                  ("ctrl", "shift", "t"), ("ctrl", "shift", "n")):
        assert chord in DesktopSurface._CHORDS, chord
    assert DesktopSurface._VK["="] == 0xBB
    assert DesktopSurface._VK["-"] == 0xBD


# ---------------------------------------------------------- parser
@pytest.mark.parametrize("text", [
    "go back", "go forward", "refresh", "zoom out",
    "scroll down", "scroll up", "restore closed tab",
    "next tab", "previous tab", "reload the page",
])
def test_browser_verb_is_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent)
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "allow camera for this site",
    "allow notifications from this site",
    "block camera for this site",
    "switch chrome profile to work",
    "add this extension",
    "close the tab group",
    "clear browsing history",
])
def test_permission_and_identity_commits_gated(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "don't go back", "how to zoom out", "how do i go back",
])
def test_negated_or_howto_browser_verb_not_operator(text):
    assert parse(text).intent != "operator_task", text

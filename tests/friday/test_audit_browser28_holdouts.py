"""Audit browser28 holdouts: strict-bool, URL/origin, bounds, honesty.

VM-only fakes; no network, no real browser, no PC.
"""
from __future__ import annotations

import asyncio
import math
import sys
import types

import pytest


# ---------------------------------------------------------------- url_resolve
def test_url_resolve_rejects_userinfo_port0_backslash_huge_del():
    from friday.actions.url_resolve import resolve_target_url
    assert resolve_target_url("https://user:pass@example.com/") is None
    assert resolve_target_url("https://example.com:0/") is None
    assert resolve_target_url("https://example.com\\@evil.example/") is None
    assert resolve_target_url("https://example.com/" + "a" * 9000) is None
    assert resolve_target_url("https://example.com/\x7f") is None
    assert resolve_target_url("example.com:0/p") is None


# ------------------------------------------------------------ browser_unknown
def test_browser_unknown_strict_bool_and_bounds():
    from friday.browser_unknown import (
        empty_unknown, landed_unknown, measured_viewport, result_notes)
    obj = types.SimpleNamespace(_read_unknown=0, last_error=None)
    assert empty_unknown(obj, "", "text") is not None  # 0 is not known-clean
    obj2 = types.SimpleNamespace(links_supported="false", last_error=None)
    assert empty_unknown(obj2, [], "links") is not None
    assert measured_viewport({"width": 800, "height": 600,
                              "estimated": "true"})[2] is not None
    assert measured_viewport({"width": 800, "height": 600,
                              "ok": "false"})[2] is not None
    assert measured_viewport({"width": 10 ** 12, "height": 600})[2] is not None
    assert landed_unknown({"ok": "false", "settle_error": "x"}) is False
    assert result_notes({"ok": True, "partial": "false"}) == []
    notes = result_notes({"ok": True, "settle_error": "https://x.example/?t=SECRET" + "y" * 900})
    assert notes and "SECRET" not in notes[0] and len(notes[0]) < 400


# ---------------------------------------------------------- verification_wall
def test_verification_wall_strict_available_and_non_str_reads():
    from friday.capabilities.verification_wall import (
        _wall_state, wait_for_human_verification)
    ctrl = types.SimpleNamespace(available="false",
                                 current_url=lambda: "https://x.example",
                                 read_text=lambda n=0: "hello")
    assert wait_for_human_verification(ctrl, timeout=0.01) is False
    bad = types.SimpleNamespace(available=True, current_url=lambda: 123,
                                read_text=lambda n=0: 456, last_error=None)
    assert _wall_state(bad) is None  # unknown, never raises / never clean


# -------------------------------------------------------------- browser actions
class _Auto:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def navigate_to(self, url):
        self.calls.append(url)
        return self.result

    def click_text(self, text):
        self.calls.append(text)
        return self.result

    def type_into(self, hint, text):
        self.calls.append((hint, text))
        return self.result


# ------------------------------------------------------------- browser_strategy
def test_strategy_strict_optins_and_never_raises():
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)
    s = resolve_browser_strategy(
        "open a page", cdp_enabled_fn=lambda: True,
        cdp_reachable_fn=lambda p: "false",
        chrome_running_fn=lambda p: True,
        explicit_dedicated_fallback="false")
    assert s.mode == BrowserMode.DESKTOP_CONTROL
    assert s.is_dedicated_fallback is False
    s2 = resolve_browser_strategy(
        123, cdp_enabled_fn=lambda: "false",
        cdp_reachable_fn=lambda p: True, chrome_running_fn=lambda p: False)
    assert s2.mode == BrowserMode.DESKTOP_CONTROL

    def boom(p):
        raise RuntimeError("probe died")
    s3 = resolve_browser_strategy(
        "open a page", cdp_enabled_fn=lambda: True,
        cdp_reachable_fn=boom, chrome_running_fn=lambda p: False)
    assert s3.mode == BrowserMode.DESKTOP_CONTROL


# --------------------------------------------------------------- chrome_profiles
def test_profiles_strict_dedicated_optin():
    from friday.actions.chrome_profiles import (
        ChromeProfileError, apply_selection_to_settings, make_selection,
        selection_from_settings, ChromeProfileSelection)
    with pytest.raises(ChromeProfileError):
        selection_from_settings({
            "browser.chrome_profile_mode": "dedicated_fallback",
            "browser.allow_dedicated_fallback": "false"})
    with pytest.raises(ChromeProfileError):
        make_selection("dedicated_fallback", explicit_fallback=1)
    settings = {}
    with pytest.raises(ChromeProfileError):
        apply_selection_to_settings(settings, ChromeProfileSelection(
            mode="dedicated_fallback", explicit_fallback="false"))
    assert settings.get("browser.allow_dedicated_fallback") is not True


def test_profiles_mask_resolve_devtools_bounds(tmp_path):
    from friday.actions.chrome_profiles import (
        devtools_active_port, mask_email, resolve_profile, ChromeProfile)
    assert mask_email("a@evil.example\nInjected: x") == ""
    assert len(mask_email("a@" + "b" * 500 + ".example")) < 80
    prof = ChromeProfile(directory="Default", display_name="Main",
                         user_data_dir=str(tmp_path), is_primary=True)
    assert resolve_profile("   ", profiles=[prof]) is None
    (tmp_path / "DevToolsActivePort").write_text(
        "80\n/devtools/browser/x\n", encoding="utf-8")
    assert devtools_active_port(str(tmp_path)) is None
    (tmp_path / "DevToolsActivePort").write_text(
        "9222\n/devtools/" + "a" * 5000 + "\n", encoding="utf-8")
    assert devtools_active_port(str(tmp_path)) is None


def test_profiles_verify_timeout_data_and_dedicated_inside_real(tmp_path):
    from friday.actions.chrome_profiles import (
        ChromeProfile, ChromeProfileError, ChromeProfileSelection,
        playwright_real_chrome_kwargs, real_chrome_launch_args,
        verify_cdp_is_real_chrome)
    seen = {}

    def opener(url, timeout):
        seen["timeout"] = timeout
        return ["not", "a", "dict"]
    with pytest.raises(ChromeProfileError):
        verify_cdp_is_real_chrome("http://127.0.0.1:9222", opener=opener,
                                  timeout=math.inf)
    assert math.isfinite(seen["timeout"]) and seen["timeout"] <= 30
    real = tmp_path / "User Data"
    (real / "Profile 1").mkdir(parents=True)
    sel = ChromeProfileSelection(
        mode="dedicated_fallback", explicit_fallback=True,
        user_data_dir=str(real))
    with pytest.raises(ChromeProfileError):
        real_chrome_launch_args(
            "/opt/google/chrome/chrome", sel, debugging_port=9222,
            dedicated_user_data_dir=str(real / "Profile 1" / "sub"))
    prof = ChromeProfile(directory="Profile 1", display_name="Main",
                         user_data_dir=str(real), is_primary=True)
    real_sel = ChromeProfileSelection(mode="primary", profile=prof,
                                      user_data_dir=str(real))
    kw = playwright_real_chrome_kwargs(
        real_sel, chrome_exe="/opt/google/chrome/chrome", headless="false")
    assert kw["headless"] is False
    with pytest.raises(ChromeProfileError):
        real_chrome_launch_args(
            "/opt/google/chrome/chrome", real_sel, debugging_port=9222,
            start_url="https://user:pass@example.com/")


# --------------------------------------------------------------- chrome_launcher
def test_launcher_cdp_reachable_validates_inputs():
    from friday.actions.chrome_launcher import cdp_reachable
    assert cdp_reachable(99999) is False
    assert cdp_reachable("9222") is False
    assert cdp_reachable(True) is False
    assert cdp_reachable(9222, host="example.com", timeout=0.01) is False
    assert cdp_reachable(9222, timeout=math.inf) is False
    assert cdp_reachable(9222, timeout=-1) is False


def test_launcher_strict_trust_force_and_verify_result(monkeypatch):
    from friday.actions import chrome_launcher as cl
    from friday.actions.chrome_profiles import ChromeProfileSelection
    monkeypatch.setattr(cl, "cdp_reachable", lambda port, **k: True)
    monkeypatch.setattr(cl, "devtools_active_port", lambda *a, **k: None)
    sel = ChromeProfileSelection(mode="primary", user_data_dir="/tmp/x")
    # verify() returning False is a refusal, not a pass
    r = cl.ensure_chrome_debug(port=9222, selection=sel,
                               verify_fn=lambda ep: False,
                               trust_existing_cdp=True)
    assert r.ok is False
    # trust_existing_cdp="false" must not trust an unverifiable profile
    r2 = cl.ensure_chrome_debug(port=9222, selection=sel,
                                verify_fn=lambda ep: {"ok": True},
                                trust_existing_cdp="false")
    assert r2.ok is False
    # verify raising a non-profile error: never-raises contract
    def bad_verify(ep):
        raise ValueError("boom https://x.example/?token=SECRET")
    r3 = cl.ensure_chrome_debug(port=9222, selection=sel,
                                verify_fn=bad_verify, trust_existing_cdp=True)
    assert r3.ok is False and "SECRET" not in r3.error


def test_launcher_chrome_running_probe_failure_is_unknown(
        monkeypatch, tmp_path):
    # Windows probe naming is tasklist/chrome.exe, never the
    # POSIX pgrep/google-chrome spelling, and the probe runs
    # through run_bounded: fake at Popen (a subprocess.run
    # fake intercepts nothing and the real System32 tasklist
    # answers instead). SYSTEMROOT points at an empty fake
    # root so the System32 preference cannot preempt the
    # planted PATH tasklist on a real Windows host either.
    import io
    import os
    import subprocess

    from friday.actions import chrome_launcher as cl
    bindir = tmp_path / "bin"
    bindir.mkdir()
    tool = bindir / "tasklist.exe"
    tool.write_text("#!/bin/sh\n", encoding="utf-8")
    tool.chmod(0o755)
    fake_root = tmp_path / "Windows"
    fake_root.mkdir()
    monkeypatch.setattr(cl.sys, "platform", "win32")
    monkeypatch.setattr(cl, "cdp_reachable", lambda port, **k: False)
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("SYSTEMROOT", str(fake_root))
    monkeypatch.setenv("WINDIR", str(fake_root))
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-" + "A" * 40)
    seen = {}

    class Proc:
        returncode = 1
        pid = 4242

        def __init__(self):
            self.stdin = io.StringIO()
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"denied")

        def wait(self, timeout=None):
            return 1

        def poll(self):
            return 1

    def fake_popen(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        return Proc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    cl.last_chrome_probe_error = ""
    assert cl.chrome_running_without_debug(9222) is False
    # Unknown, not known-not-running, and named for the tool
    # that actually failed on this platform.
    assert cl.last_chrome_probe_error == "tasklist exited 1"
    assert os.path.basename(seen["argv"][0]).casefold() == \
        "tasklist.exe"
    assert os.path.dirname(seen["argv"][0]).casefold() == \
        str(bindir).casefold()
    assert "IMAGENAME eq chrome.exe" in seen["argv"]
    assert "google-chrome" not in " ".join(seen["argv"])
    assert "NVIDIA_API_KEY" not in seen["env"]

    def boom(argv, **kwargs):
        raise OSError("no tasklist")

    monkeypatch.setattr(subprocess, "Popen", boom)
    assert cl.chrome_running_without_debug(9222) is False
    assert cl.last_chrome_probe_error == "OSError"


# ------------------------------------------------------------ browser_controller
def _controller_with_page(page):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._started = True

    def submit(coro):
        return asyncio.run(coro)
    c._submit = submit
    return c


def test_controller_strict_init_and_ports():
    from friday.actions.browser_controller import BrowserController
    c = BrowserController(dedicated_fallback_explicit="false",
                          launch_real_profile_if_needed="false",
                          trusted_cdp_port="9222@evil.example",
                          remote_debug_port=99999)
    assert c._dedicated_fallback_explicit is False
    assert c._launch_real_profile_if_needed is False
    assert c._trusted_cdp_port is None
    assert c._remote_debug_port is None


def test_controller_download_traversal_contained(tmp_path):
    class Loc:
        async def click(self, timeout=None):
            pass

    class DL:
        suggested_filename = "../../evil.sh"

        async def save_as(self, path):
            self.saved = path

    dl = DL()

    class Expect:
        async def __aenter__(self):
            return types.SimpleNamespace(value=self._v())

        async def _v(self):
            return dl

        async def __aexit__(self, *a):
            return False

    class Page:
        url = "https://example.com"

        def expect_download(self, timeout=None):
            return Expect()

        async def evaluate(self, script, *a):
            return 0

    c = _controller_with_page(Page())

    async def locate(el):
        return Loc(), None
    c._locate = locate
    dest = tmp_path / "dl"
    r = c.download_file(0, [{"index": 0, "x": 1, "y": 1}],
                        dest_dir=str(dest))
    assert r["ok"] is True
    assert str(dest) in r["path"] and ".." not in r["path"]
    assert r["filename"] == "evil.sh"


def test_controller_js_injection_and_bounds():
    seen = []

    class Page:
        url = "https://example.com"

        async def evaluate(self, script, *a):
            seen.append(script)
            return 0

    c = _controller_with_page(Page())

    async def locate(el):
        return None, None
    c._locate = locate
    r = c.click_index(0, [{"index": 0, "x": 1,
                           "y": "0);globalThis.pwned=1;//", "text": "x"}])
    assert r["ok"] is False
    assert not any("pwned" in str(s) for s in seen)
    assert c.scroll("down", amount=math.nan)["ok"] is False
    assert c.switch_tab(True)["ok"] is False
    assert c.upload_file([])["ok"] is False
    assert c.click_xy(math.inf, 10)["ok"] is False


def test_controller_viewport_read_cap_dialog_dedupe():
    caps = []

    class Page:
        url = "https://example.com"
        viewport_size = {"width": -5, "height": 600}

        async def evaluate(self, script, *a):
            caps.append(a[0] if a else None)
            return "hello"

        def on(self, event, handler):
            caps.append(event)

    page = Page()
    c = _controller_with_page(page)
    vp = c.viewport_size()
    assert vp["ok"] is False and vp["estimated"] is True
    assert c.read_text(10 ** 9) == "hello"
    assert [c for c in caps if isinstance(c, int)][0] <= 200_000
    assert c._attach_dialog_handler(page) is True
    assert c._attach_dialog_handler(page) is True
    assert caps.count("dialog") == 1


# -------------------------------------------------------------- desktop_browser
@pytest.fixture()
def fake_pyautogui(monkeypatch):
    mod = types.ModuleType("pyautogui")
    mod.calls = []
    mod.hotkey = lambda *a: mod.calls.append(("hotkey", a))
    mod.press = lambda *a: mod.calls.append(("press", a))
    mod.typewrite = lambda text, interval=0: mod.calls.append(("type", text))
    mod.click = lambda x, y: mod.calls.append(("click", x, y))
    mod.scroll = lambda amount: mod.calls.append(("scroll", amount))
    mod.getActiveWindow = lambda: None
    monkeypatch.setitem(sys.modules, "pyautogui", mod)
    return mod


def test_desktop_navigate_scheme_ssrf_newline_refused(fake_pyautogui):
    from friday.actions.desktop_browser import DesktopBrowserController
    c = DesktopBrowserController()
    c._started = True
    for url in ("file:///etc/passwd", "javascript:alert(1)",
                "http://169.254.169.254/latest/meta-data/",
                "https://user:pass@example.com/",
                "https://example.com/\nmalicious"):
        assert c.navigate(url)["ok"] is False, url
    assert not any(call[0] == "type" for call in fake_pyautogui.calls)
    assert c.search_web("query\ninjected")["ok"] is False
    assert c.type_text("hello", selector="#field")["selector_ignored"] is True


def test_desktop_strict_foreground_bounds_and_available(fake_pyautogui):
    from friday.actions.desktop_browser import DesktopBrowserController
    c = DesktopBrowserController()
    assert c.available is True
    win = types.SimpleNamespace(isMinimized=False, isActive="false",
                                activate=lambda: None)
    c._window = win
    assert c._ensure_foreground() is False
    assert c._foreground_verified is False
    c._window = None
    assert c.click_xy(math.nan, 5)["ok"] is False
    assert c.click_xy(10 ** 9, 5)["ok"] is False
    assert c.scroll("down", amount=-600)["ok"] is False
    assert c.press("ctrl++l")["ok"] is False
    fake_pyautogui.getActiveWindow = lambda: types.SimpleNamespace(
        width=10 ** 9, height=800)
    assert c.viewport_size()["estimated"] is True


def test_desktop_read_override_capped_and_typed(fake_pyautogui):
    from friday.actions.desktop_browser import DesktopBrowserController
    c = DesktopBrowserController()
    c.read_text = lambda max_chars=4000: "x" * 10000
    assert len(c._read_text_impl(10)) == 10
    c2 = DesktopBrowserController()

    def boom(max_chars=4000):
        raise RuntimeError("override died")
    c2.read_text = boom
    assert c2._read_text_impl(10) == ""
    assert c2._read_unknown is True


# ---------------------------------------------------------------- windows/chrome
def test_windows_chrome_strict_consent_and_endpoint(monkeypatch):
    from friday.windows.chrome import ChromeBridge, ChromeSession
    from friday.windows.uia import SurfaceUnavailable
    bridge = ChromeBridge(connector=lambda mode: ChromeSession(
        mode="real_profile", connected="false"))
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_real_profile(user_present="false")
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_real_profile(user_present=True)  # connected not True
    with pytest.raises(SurfaceUnavailable):
        ChromeBridge(profile_dir=None).connect_dedicated_profile(
            explicit_fallback="false")
    # Overlong query is refused, never silently truncated into
    # a different search; a bounded query stays bounded.
    with pytest.raises(ValueError):
        ChromeBridge.gmail_url("q" * 5000)
    assert len(ChromeBridge.gmail_url("q" * 2000)) < 3000
    with pytest.raises((TypeError, ValueError)):
        ChromeBridge.gmail_url(123)


def test_windows_chrome_remote_endpoint_refused(monkeypatch, tmp_path):
    from friday.windows.chrome import ChromeBridge
    from friday.windows.uia import SurfaceUnavailable
    from friday.actions import chrome_profiles as cp
    sel = cp.ChromeProfileSelection(
        mode="primary",
        profile=cp.ChromeProfile(directory="Profile 1", display_name="Main",
                                 user_data_dir=str(tmp_path), is_primary=True),
        user_data_dir=str(tmp_path))
    bridge = ChromeBridge(settings=None, user_data_dir=str(tmp_path))
    bridge._selection = lambda: sel
    monkeypatch.setattr(cp, "devtools_active_port",
                        lambda udd: {"port": 9222})
    monkeypatch.setenv("JARVIS_CDP_ENDPOINT", "http://evil.example:9222")
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_real_profile(user_present=True)
    monkeypatch.setenv("JARVIS_CDP_ENDPOINT", "http://127.0.0.1:notaport")
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_real_profile(user_present=True)


# ------------------------------------------------------------------- web_agent
def test_web_agent_bounds_and_strict_available():
    from friday.capabilities.web_agent import WebAgent
    browser = types.SimpleNamespace(available="false")
    agent = WebAgent(browser, object(), max_steps=10 ** 9, vision=object())
    assert agent._max_steps <= 100
    result = agent.run("goal")
    assert result.achieved is False and "no browser" in result.stuck_reason
    assert agent._parse(123)["action"] == "stuck"
    assert agent._parse("x" * 100000)["action"] == "stuck"


def test_web_agent_decision_fields_sanitised():
    from friday.capabilities.web_agent import WebAgent

    class Browser:
        available = True
        last_error = None

        def observe_interactive(self):
            return {"ok": True, "url": "https://example.com", "title": "t",
                    "elements": [{"index": 0, "text": "Go", "role": "button",
                                  "editable": "false", "in_view": "false"}]}

        def read_text(self, n=0):
            return "page text here"

        def current_url(self):
            return "https://example.com"

        def click_index(self, index, elements):
            return {"ok": "false", "error": "no"}

    agent = WebAgent(Browser(), object(), max_steps=2, vision=object())
    decisions = iter([{"action": "click", "index": True, "why": 123},
                      {"action": "stuck", "why": 456}])
    agent._decide = lambda *a, **k: next(decisions)
    result = agent.run("goal")  # must not raise on non-str why/index
    assert result.achieved is False
    assert all(isinstance(h, str) and len(h) < 500 for h in result.history)


def test_web_agent_vision_coords_bool_and_edge():
    from friday.capabilities.web_agent import WebAgent, WebAgentResult
    clicks = []

    class Browser:
        available = True
        last_error = None

        def screenshot_image(self):
            return types.SimpleNamespace(
                image=object(), width=1000, height=800)

        def viewport_size(self):
            return {"width": 1000, "height": 800, "ok": True,
                    "estimated": False}

        def click_xy(self, x, y):
            clicks.append((x, y))
            return {"ok": True}

    async def locate_edge(shot, desc):
        return (1.0, 1.0)
    vision = types.SimpleNamespace(
        available=True, locate_element=locate_edge)
    agent = WebAgent(Browser(), object(), vision=vision)
    status = agent._click_via_vision("button", WebAgentResult(goal="g"))
    assert status.startswith("clicked")
    assert clicks and clicks[0][0] < 1000 and clicks[0][1] < 800
    async def locate_bool(shot, desc):
        return (True, 0.5)
    vision.locate_element = locate_bool
    status2 = agent._click_via_vision("button", WebAgentResult(goal="g"))
    assert status2.startswith("not clicked")


# ------------------------------------------------------------------ web_search
def test_web_search_parse_bounds_and_scheme():
    from friday.capabilities.web_search import parse_ddg_html
    body = ('<a class="result__a" href="javascript:alert(1)">bad</a>'
            '<a class="result__a" href="https://user:pass@example.com/">x</a>'
            '<a class="result__a" href="https://example.com/">'
            + "t" * 5000 + "</a>")
    hits = parse_ddg_html(body)
    assert [h.url for h in hits] == ["https://example.com/"]
    assert len(hits[0].title) <= 300
    assert parse_ddg_html(b"<html></html>") == []
    assert parse_ddg_html(None) == []


def test_web_search_bounds_strict_loopback_and_redaction(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    from friday.capabilities.web_search import gather, http_search
    from friday.verification.evidence_law import ExecutionEvidence
    seen = []

    def fetch(method, url, **kw):
        seen.append((url, kw))
        if "duckduckgo" in url:
            return types.SimpleNamespace(
                status=200,
                text='<a class="result__a" href="https://example.com/">'
                     "Example</a>"
                     '<a class="result__snippet">snippet text</a>')
        return types.SimpleNamespace(status=200, text="<p>page body</p>")

    out = http_search("q", timeout=math.inf, max_results=10 ** 9,
                      fetch=fetch)
    assert out.ok is True and len(out.hits) <= 25
    # Negative count is not a slice-from-the-end licence.
    assert http_search("q", max_results=-1, fetch=fetch).ok is False
    assert all(math.isfinite(kw["timeout"]) and kw["timeout"] <= 60
               for _, kw in seen)
    # Negative read budget is no budget: refused, no fetch.
    seen.clear()
    refused = gather("q", ExecutionEvidence(), max_sources=3,
                     max_chars_per_source=-5,
                     allow_loopback="false", fetch=fetch)
    assert refused.error and not seen
    seen.clear()
    result = gather("q", ExecutionEvidence(), max_sources=3,
                    max_chars_per_source=500, allow_loopback="false",
                    fetch=fetch)
    page_calls = [kw for url, kw in seen if "example.com" in url]
    assert page_calls and page_calls[0]["allow_loopback"] is False
    assert len(result.gathered_text) < 5000

    def bad_fetch(method, url, **kw):
        raise RuntimeError("failed https://x.example/?q=SECRETQUERY")
    out2 = http_search("q", fetch=bad_fetch)
    assert out2.ok is False and "SECRETQUERY" not in out2.error
    assert len(out2.error) < 1000


# -------------------------------------------------------------------- research
def test_research_link_selection_origin_rules():
    from friday.capabilities.research import _select_best_links
    links = [
        {"href": "https://user:pass@example.com/a"},
        {"href": "http://127.0.0.1/admin"},
        {"href": "https://notgoogle.com/a"},
        {"href": "https://sub.google.com/a"},
        {"href": "https://example.gov.evil.com/a"},
        {"href": "https://real.example.gov/a"},
        {"href": "httpevil://example.com/a"},
    ]
    urls = _select_best_links(links, 10)
    assert "https://notgoogle.com/a" in urls
    assert "https://real.example.gov/a" in urls
    assert not any("user:pass" in u or "127.0.0.1" in u
                   or "sub.google.com" in u or "httpevil" in u for u in urls)
    assert _select_best_links(links, -1) == []
    # .gov preference only for a real .gov suffix
    assert urls[0] == "https://real.example.gov/a"


def test_research_decode_and_discover_and_success(monkeypatch):
    from friday.capabilities.research import (
        ResearchResult, _decode_ddg_redirect, _discover_urls_browserless)
    evil = "https://evil.example/duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2F"
    assert _decode_ddg_redirect(evil) == evil
    js = ("https://duckduckgo.com/l/?uddg="
          "javascript%3Aalert(1)")
    assert not _decode_ddg_redirect(js).startswith("javascript:")
    r = ResearchResult(query="q", sources_read=1, gathered_text="text",
                       blocked=True)
    assert r.success is False
    # Failed discovery is unknown, never "no sources exist".
    import friday.capabilities.web_search as web_search
    monkeypatch.setattr(web_search, "http_search", lambda q, **k:
                        types.SimpleNamespace(
                            ok=False, hits=[], error="providers down"))
    urls, err = _discover_urls_browserless("q", 3)
    assert urls == [] and err and "providers down" in err


def test_research_strict_ok_and_unknown_redaction(monkeypatch):
    from friday.capabilities import research as research_mod
    from friday.verification.evidence_law import ExecutionEvidence

    class Browser:
        available = True
        last_error = None
        links_supported = True

        def search_web(self, query):
            return {"ok": "false", "error": "no", "text": "results",
                    "links": [{"href": "https://example.com/page"}]}

        def current_url(self):
            return "https://example.com"

        def navigate(self, url):
            return {"ok": True, "url": url}

        def read_text(self, max_chars=2500):
            return "page content that must not be gathered"

    result = research_mod.research("q", Browser(), ExecutionEvidence())
    assert result.success is False and result.sources_read == 0
    assert "must not be gathered" not in result.gathered_text


# ------------------------------------------------------------------- dom_settle
def test_dom_settle_unhashable_kind_and_huge_signature():
    from friday.dom_settle import _normalise, settle_page

    class Page:
        url = "https://example.com"

        async def evaluate(self, script):
            return ["x" * 100000, 1]

        async def wait_for_timeout(self, ms):
            return None

    outcome = asyncio.run(settle_page(Page(), 0.2, kind=["dom"]))
    assert outcome.settled is True
    a = _normalise("a" * 100000)
    b = _normalise("a" * 99999 + "b")
    assert a != b and len(repr(a)) < 500


def test_controller_locator_click_failure_not_reclicked():
    clicks = []

    class Loc:
        async def scroll_into_view_if_needed(self, timeout=None):
            pass

        async def click(self, timeout=None):
            clicks.append("locator")
            raise RuntimeError("click timed out after dispatch")

    class Page:
        url = "https://example.com"

        async def evaluate(self, script, *a):
            return ["https://example.com", "complete", "t", 10, 5, 0, 0]

    c = _controller_with_page(Page())

    async def locate(el):
        return Loc(), None
    c._locate = locate
    async def coords_click(x, y):
        clicks.append("coords")
    c._page.mouse = types.SimpleNamespace(click=coords_click)
    r = c.click_index(0, [{"index": 0, "x": 5, "y": 400, "text": "Go"}])
    # Landed-unknown: exactly one click attempt, typed unknown.
    assert clicks == ["locator"]
    assert r["ok"] is True and r.get("changed_unknown") is True

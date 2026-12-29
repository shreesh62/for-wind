"""Audit-fixes47 browser holdouts: owning-stream residuals.

VM-only fakes/static; no network, browser, PC, mic or speaker.
"""
from __future__ import annotations

import asyncio
import sys
import types

import pytest


def _controller(page):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._started = True
    c._submit = lambda coro: asyncio.run(coro)
    return c


def _fake_pyautogui(monkeypatch, **over):
    mod = types.ModuleType("pyautogui")
    mod.calls = []
    mod.hotkey = lambda *a: mod.calls.append(("hotkey", a))
    mod.press = lambda *a: mod.calls.append(("press", a))
    mod.typewrite = lambda text, interval=0: mod.calls.append(
        ("type", text))
    mod.click = lambda x, y: mod.calls.append(("click", x, y))
    mod.scroll = lambda amount: mod.calls.append(("scroll", amount))
    mod.getActiveWindow = lambda: None
    mod.position = lambda: (0, 0)
    mod.moveTo = lambda *a, **k: None
    for k, v in over.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, "pyautogui", mod)
    return mod


# --------------------------------------------------------------- browser.py


# ------------------------------------------------------------ url_resolve
def test_url_resolve_zone_and_unicode_dot_refused():
    from friday.actions.url_resolve import resolve_target_url
    assert resolve_target_url("https://[fe80::1%25eth0]/") is None
    assert resolve_target_url("https://example。com/") is None
    assert resolve_target_url("https://example．com/") is None
    assert resolve_target_url("https://%31%32%37.0.0.1/") is None
    assert resolve_target_url("https://example.com/") is not None


# --------------------------------------------------------- browser_strategy
def test_strategy_dedicated_never_for_session_goal(monkeypatch):
    import friday.config.browser_config as bc
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)
    choice = types.SimpleNamespace(
        configured_missing=False, is_dedicated_fallback=True,
        display_name="J", label="ded", profile_directory="Default",
        user_data_dir="/tmp/ded")
    monkeypatch.setattr(
        bc, "resolve_browser_choice",
        lambda settings=None, explicit_dedicated_fallback=False: choice)
    for reachable, running in ((False, False), (False, True)):
        s = resolve_browser_strategy(
            "open my gmail inbox",
            cdp_reachable_fn=lambda p: reachable,
            chrome_running_fn=lambda p: running,
            cdp_enabled_fn=lambda: True,
            explicit_dedicated_fallback=True)
        assert s.mode == BrowserMode.DESKTOP_CONTROL
        assert s.is_dedicated_fallback is False
        assert s.needs_user_session is True


def test_strategy_goal_unicode_and_choice_snapshot(monkeypatch):
    import friday.config.browser_config as bc
    from friday.actions.browser_strategy import (
        BrowserMode, goal_needs_user_session, resolve_browser_strategy)
    assert goal_needs_user_session("open ｉｎｓｔａｇｒａｍ") is True
    assert goal_needs_user_session("open insta\u200bgram dms") is True

    class Flip:
        configured_missing = False
        is_dedicated_fallback = False
        profile_directory = "Profile 1"
        user_data_dir = "/tmp/udd"
        label = "real"
        _n = 0

        @property
        def display_name(self):
            Flip._n += 1
            return "First" if Flip._n == 1 else "Swapped"

    monkeypatch.setattr(
        bc, "resolve_browser_choice",
        lambda settings=None, explicit_dedicated_fallback=False: Flip())
    s = resolve_browser_strategy(
        "research things", cdp_reachable_fn=lambda p: True,
        chrome_running_fn=lambda p: False, cdp_enabled_fn=lambda: True)
    assert s.mode == BrowserMode.CDP_REUSE
    assert s.profile_display_name == "First"


def test_strategy_contradictory_dedicated_flag_normalised():
    from friday.actions.browser_strategy import BrowserMode, BrowserStrategy
    s = BrowserStrategy(mode=BrowserMode.DESKTOP_CONTROL, reason="x",
                        needs_user_session=False,
                        is_dedicated_fallback=True)
    assert s.is_dedicated_fallback is False
    s2 = BrowserStrategy(mode=BrowserMode.CDP_DEDICATED, reason="x",
                         needs_user_session=False,
                         is_dedicated_fallback=False)
    assert s2.is_dedicated_fallback is True


# -------------------------------------------------------- browser_controller
def test_controller_landed_echo_secret_label_variants():
    from friday.actions.browser_controller import _landed_echo
    for el in ({"name": "authCode"}, {"name": "cardNumber"},
               {"name": "securityCode"}, {"name": "privateKey"},
               {"name": "seedPhrase"}, {"name": "recoveryCode"},
               {"autocomplete": "cc-number"},
               {"name": "x" * 6000 + " password"},
               {"type": "PASSWORD"}):
        assert _landed_echo("SECRETVALUE", el) == "[redacted]", el
    assert _landed_echo("hello", {"name": "search"}) == "hello"


def test_controller_negative_index_and_coords_refused():
    from friday.actions.browser_controller import _find_element
    assert _find_element(-1, [{"index": -1}]) is None
    assert _find_element(0, [{"index": 0}]) is not None

    class Page:
        url = "https://example.com"

        async def evaluate(self, script, *a):
            return 0

    c = _controller(Page())

    async def locate(el):
        return None, None
    c._locate = locate
    r = c.click_index(0, [{"index": 0, "x": -50, "y": 10,
                           "text": "Send"}])
    assert r["ok"] is False
    r2 = c.fill_index(0, "hi", [{"index": 0, "x": 10, "y": -5,
                                 "text": "Field", "editable": True}])
    assert r2["ok"] is False


def test_controller_fill_non_editable_and_upload_ambiguous_target(
        tmp_path):
    class Loc:
        async def count(self):
            return 1

        async def scroll_into_view_if_needed(self, timeout=None):
            return None

        async def fill(self, value, timeout=None):
            return None

        async def input_value(self, timeout=None):
            return "hi"

        async def set_input_files(self, files, timeout=None):
            return None
    loc = Loc()
    loc.first = loc

    class Page:
        url = "https://example.com"

        def locator(self, sel):
            return loc

        def get_by_text(self, text, exact=False):
            return loc

        async def wait_for_timeout(self, ms):
            return None

    c = _controller(Page())
    r = c.fill_index(0, "hi", [{"index": 0, "x": 1, "y": 1,
                                "text": "Button", "editable": False}])
    assert r["ok"] is False
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    r2 = c.upload_file([str(f)], index=0,
                       elements=[{"index": 0, "x": 1, "y": 1}],
                       selector="input[type=file]")
    assert r2["ok"] is False


def test_controller_mutating_exception_landed_unknown():
    class Page:
        url = "https://example.com"

        async def goto(self, *a, **k):
            raise RuntimeError("landed then boom")

        def get_by_text(self, text, exact=False):
            raise RuntimeError("boom")

    class Keyboard:
        async def press(self, key):
            raise RuntimeError("submitted then boom")

        async def type(self, text):
            raise RuntimeError("typed then boom")

    class Mouse:
        async def click(self, x, y):
            raise RuntimeError("clicked then boom")

    page = Page()
    page.keyboard = Keyboard()
    page.mouse = Mouse()
    c = _controller(page)
    c._resolver = lambda host, port, proto=None: [
        (2, 1, 6, "", ("93.184.216.34", port))]
    for result in (c.navigate("https://example.com/"),
                   c.click("Send"), c.type_text("hello"),
                   c.press("Enter"), c.click_xy(10, 10),
                   c.search_web("hello")):
        assert result["ok"] is False, result
        assert result.get("landed_unknown") is True, result
        assert result.get("do_not_retry") is True, result


def test_controller_huge_index_and_scroll_direction_bounded():
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    r = c.scroll("x" * 100000)
    assert r["ok"] is False and len(r["error"]) <= 200
    assert "x" * 100 not in r["error"]

    class Page:
        url = "https://example.com"
    c2 = _controller(Page())
    r2 = c2.click_index(10 ** 5000, [])
    assert r2["ok"] is False
    assert "4300" not in r2["error"] and len(r2["error"]) <= 200
    r3 = c2.switch_tab(10 ** 5000)
    assert r3["ok"] is False and len(r3["error"]) <= 200


def test_controller_attach_ambiguous_context_and_verdict():
    from friday.actions.browser_controller import BrowserController
    from friday.actions.chrome_profiles import ChromeProfileError

    async def run(verdict, contexts):
        c = BrowserController(verify_fn=lambda ep: verdict)

        async def connect(endpoint):
            return types.SimpleNamespace(contexts=contexts)
        c._playwright = types.SimpleNamespace(
            chromium=types.SimpleNamespace(connect_over_cdp=connect))
        c._adopt_user_tab = lambda ctx: asyncio.sleep(
            0, result=types.SimpleNamespace(url="https://example.com"))
        c._attach_dialog_handler = lambda page: True
        await c._attach_cdp("http://127.0.0.1:9222",
                            "cdp_real_profile", "label")
        return c

    ctx = types.SimpleNamespace(pages=[])
    with pytest.raises(ChromeProfileError):
        asyncio.run(run({"is_real_chrome": True}, [ctx, ctx]))
    with pytest.raises(ChromeProfileError):
        asyncio.run(run(
            {"is_real_chrome": True, "failed": True}, [ctx]))
    with pytest.raises(ChromeProfileError):
        asyncio.run(run(
            {"is_real_chrome": True, "error_code": 7}, [ctx]))
    with pytest.raises(ChromeProfileError):
        asyncio.run(run(
            {"is_real_chrome": True, "status": ["failed"]}, [ctx]))
    # evil endpoint shape refused even if injected verifier approves
    c = BrowserController(
        verify_fn=lambda ep: {"is_real_chrome": True})
    with pytest.raises(ChromeProfileError):
        asyncio.run(c._attach_cdp(
            "http://evil.example:9222", "cdp_real_profile", "label"))


def test_controller_shutdown_clears_stale_identity():
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._profile_label = "Old Profile"
    c._adopted_existing_tab = True
    c._adopted_url = "https://example.com/?token=SECRETVALUE"
    c._last_dialog = {"type": "alert", "message": "hi",
                      "handled": True}
    c._read_truncated = True
    c._shutdown_loop()
    view = c.status_view()
    assert view["profile_label"] == ""
    assert view["adopted_existing_tab"] is False
    assert "SECRETVALUE" not in str(view)
    assert c.last_dialog() is None
    assert c._read_truncated is False


def test_controller_record_result_contradictory_shapes():
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._error = None
    c._record_result("failed", None)
    assert c._error
    c._error = None
    c._record_result([{"ok": True, "error_code": 7}], None)
    assert c._error
    c._error = None
    c._record_result([{"ok": True, "status": "failed"}], None)
    assert c._error


def test_controller_read_text_failure_shape_not_partial_text():
    class Page:
        async def evaluate(self, script, *a):
            return {"text": "hello", "total": 5, "ok": False,
                    "error": "read failed"}
    c = _controller(Page())
    assert c.read_text(100) == ""
    assert c._error and "truncated" not in c._error

    class Page2:
        async def evaluate(self, script, *a):
            return {"text": "hello", "total": 2}
    c2 = _controller(Page2())
    assert c2.read_text(100) == "hello"
    assert c2._error  # total contradicts text: partial, not clean


def test_controller_links_userinfo_stripped():
    class Page:
        async def eval_on_selector_all(self, sel, script):
            return {"links": [
                {"text": "x",
                 "href": "https://user:pass@example.com/p?q=1"}],
                "total": 1}
    c = _controller(Page())
    links = c.get_links()
    assert links and "pass" not in links[0]["href"]
    assert "user" not in links[0]["href"]


def test_controller_locate_exact_text_identity():
    seen = {}

    class Loc:
        async def count(self):
            return 1
    loc = Loc()
    loc.first = loc

    class Page:
        url = "https://example.com"

        def locator(self, sel):
            raise RuntimeError("no selector")

        def get_by_text(self, text, exact=False):
            seen["exact"] = exact
            return loc

        def get_by_role(self, role, name=None, exact=False):
            seen["role_exact"] = exact
            return loc
    c = _controller(Page())
    found, _err = asyncio.run(c._locate(
        {"text": "Send", "tag": "button", "selector": ""}))
    assert found is not None
    assert seen.get("exact") is True


def test_controller_observe_secret_field_text_redacted():
    class Page:
        url = "https://example.com"

        async def wait_for_load_state(self, *a, **k):
            return None

        async def title(self):
            return "token=SECRETVALUE title"

        async def evaluate(self, script, *a):
            return [{"index": 0, "role": "textbox", "tag": "input",
                     "text": "SECRETVALUE", "editable": True,
                     "selector": "#authCode", "truncated_label": False,
                     "disabled": False, "visible": True,
                     "in_view": True, "x": 10, "y": 10,
                     "type": "text", "name": "authCode"}]
    c = _controller(Page())
    # settle_page would evaluate on the fake; stub via monkeypatching
    # the imported name in the controller module.
    import friday.actions.browser_controller as bcmod

    async def fake_settle(page, *a, **k):
        return types.SimpleNamespace(
            settled=True, error=None, timed_out=False,
            fields=lambda: {"settled": True})
    orig = bcmod.settle_page
    bcmod.settle_page = fake_settle
    try:
        r = c.observe_interactive()
    finally:
        bcmod.settle_page = orig
    assert r["ok"] is True
    assert "SECRETVALUE" not in str(r)


# --------------------------------------------------------- desktop_browser
def test_desktop_huge_index_no_raise(monkeypatch):
    _fake_pyautogui(monkeypatch)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    assert d.click_index(10 ** 5000, [])["ok"] is False
    assert d.fill_index(10 ** 5000, "x", [])["ok"] is False
    r = d.scroll("x" * 100000)
    assert r["ok"] is False and len(r["error"]) <= 300
    assert d.click(123)["clicked"] == ""
    assert d.search_web(123)["query"] == ""


def test_desktop_mutating_exception_landed_unknown_stale_url(
        monkeypatch):
    def boom_click(x, y):
        raise RuntimeError("clicked then boom")
    _fake_pyautogui(monkeypatch, click=boom_click)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d._last_url = "https://old.example/"
    d._url_known = True
    d._url_verified = True
    d.read_text = lambda cap=4000: "before"
    r = d.click_index(0, [{"index": 0, "x": 10, "y": 10,
                           "text": "Send"}])
    assert r["ok"] is False
    assert r.get("landed_unknown") is True
    assert r.get("do_not_retry") is True
    assert d.current_url() == ""


def test_desktop_fill_non_editable_and_negative_coords(monkeypatch):
    mod = _fake_pyautogui(monkeypatch)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d.read_text = lambda cap=4000: "hello world"
    r = d.fill_index(0, "hello", [{"index": 0, "x": 10, "y": 10,
                                   "text": "Button",
                                   "editable": False}])
    assert r["ok"] is False
    assert not any(c[0] == "type" for c in mod.calls)
    r2 = d.click_index(0, [{"index": 0, "x": -50, "y": -50,
                            "text": "Send"}])
    assert r2["ok"] is False
    assert not any(c[0] == "click" for c in mod.calls)


def test_desktop_fill_excerpt_secret_label_variants(monkeypatch):
    _fake_pyautogui(monkeypatch)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d.read_text = lambda cap=4000: "value SECRETVALUE here"
    r = d.fill_index(0, "SECRETVALUE",
                     [{"index": 0, "x": 10, "y": 10,
                       "text": "authCode", "editable": True}])
    assert r["ok"] is True
    assert "SECRETVALUE" not in r["landed"]


def test_desktop_observe_huge_coords_and_title(monkeypatch):
    _fake_pyautogui(monkeypatch)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    el = types.SimpleNamespace(
        bbox=types.SimpleNamespace(center=(10 ** 5000, 10),
                                   width=10, height=10),
        control_type="button", text="token=SECRETVALUE",
        automation_id="", confidence=0.5, enabled=True,
        visible=True, is_offscreen=False)
    ws = types.SimpleNamespace(
        ui_elements=[el], ocr_regions=[],
        active_window=types.SimpleNamespace(
            title="token=SECRETVALUE " + "y" * 600),
        sensor_errors=[])
    d._observe_world = lambda: ws
    r = d.observe_interactive()
    assert r["ok"] is True
    assert "SECRETVALUE" not in str(r)
    assert r["elements"][0]["x"] is None


def test_desktop_start_no_identity_swap_and_stop_clears_url(
        monkeypatch):
    win1 = types.SimpleNamespace(isActive=True,
                                 activate=lambda: None)
    win2 = types.SimpleNamespace(isActive=True,
                                 activate=lambda: None)
    mod = _fake_pyautogui(monkeypatch)
    mod.getActiveWindow = lambda: win1
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    assert d.start() is True
    assert d._window is win1
    mod.getActiveWindow = lambda: win2
    d._last_error = "prior diagnostic"
    assert d.start() is True
    assert d._window is win1
    d._last_url = "https://example.com/?token=SECRETVALUE"
    d._url_known = True
    d.stop()
    assert d._last_url == ""
    assert d.current_url() == ""


def test_desktop_click_disabled_or_offscreen_refused(monkeypatch):
    mod = _fake_pyautogui(monkeypatch)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    ws = types.SimpleNamespace(sensor_errors=[])
    d._observe_world = lambda: ws
    import friday.perception.priority as prio
    resolved = types.SimpleNamespace(
        bbox=(-500, -500, 100, 100),
        source=types.SimpleNamespace(value="uia"),
        enabled=False, visible=True)
    orig = prio.PerceptionResolver.find_element
    prio.PerceptionResolver.find_element = (
        lambda self, ws_, text, **k: resolved)
    try:
        r = d.click("Send")
    finally:
        prio.PerceptionResolver.find_element = orig
    assert r["ok"] is False
    assert not any(c[0] == "click" for c in mod.calls)


# ------------------------------------------------------------ chrome_*
def test_launcher_verify_strict_shape(monkeypatch):
    from friday.actions import chrome_launcher as cl
    from friday.actions.chrome_profiles import ChromeProfileSelection
    monkeypatch.setattr(cl, "cdp_reachable", lambda port, **k: True)
    monkeypatch.setattr(cl, "devtools_active_port", lambda *a, **k: None)
    sel = ChromeProfileSelection(mode="primary", user_data_dir="/tmp/x")
    for verdict in (True, {}, {"ok": True}, "false",
                    {"is_real_chrome": True, "failed": True},
                    {"is_real_chrome": True, "error": "boom"},
                    {"is_real_chrome": True,
                     "never_chromium": False}):
        r = cl.ensure_chrome_debug(
            port=9222, selection=sel, verify_fn=lambda ep, v=verdict: v,
            trust_existing_cdp=True)
        assert r.ok is False, verdict


def test_launcher_result_contradictory_and_redacted():
    from friday.actions.chrome_launcher import LaunchResult
    r = LaunchResult(ok=True, error="token=SECRETVALUE boom")
    assert r.ok is False
    assert "SECRETVALUE" not in r.error
    assert "SECRETVALUE" not in str(r.to_dict())


def test_launcher_dedicated_dir_equals_real_refused(monkeypatch,
                                                     tmp_path):
    from friday.actions import chrome_launcher as cl
    real = tmp_path / "User Data"
    real.mkdir()
    monkeypatch.setenv("JARVIS_CHROME_DEDICATED_PROFILE", str(real))
    monkeypatch.setattr(
        cl, "devtools_active_port",
        lambda udd=None, **k: {"port": 9222,
                               "endpoint": "http://127.0.0.1:9222"})
    monkeypatch.setattr(cl, "cdp_reachable", lambda port, **k: True)
    monkeypatch.setattr(cl, "_default_user_data_dir", lambda: str(real))
    r = cl.ensure_chrome_debug(
        force_dedicated=True, explicit_dedicated_fallback=True,
        verify_fn=lambda ep: {"is_real_chrome": True})
    assert r.ok is False
    assert r.used_dedicated_profile is False


def test_profiles_symlink_to_other_browser_refused(tmp_path):
    import os
    from friday.actions.chrome_profiles import (
        is_real_chrome_executable)
    target = tmp_path / "brave-browser"
    target.write_text("x", encoding="utf-8")
    link = tmp_path / "chrome"
    os.symlink(target, link)
    assert is_real_chrome_executable(str(link)) is False
    d = tmp_path / "chrome.exe"
    d.mkdir()
    assert is_real_chrome_executable(str(d)) is False


def test_profiles_primary_ambiguous_or_absent_none():
    from friday.actions.chrome_profiles import (
        ChromeProfile, primary_profile)
    dup = [ChromeProfile("Default", "A", "/u", is_primary=True),
           ChromeProfile("Profile 1", "B", "/u", is_primary=True)]
    assert primary_profile(profiles=dup) is None
    none = [ChromeProfile("Profile 1", "B", "/u"),
            ChromeProfile("Profile 2", "C", "/u")]
    assert primary_profile(profiles=none) is None


def test_profiles_sanitised_shapes():
    from friday.actions.chrome_profiles import (
        ChromeProfile, ChromeProfileSelection)
    p = ChromeProfile(directory="../evil",
                      display_name="token=SECRETVALUE",
                      user_data_dir="/u",
                      email_masked="victim@example.com",
                      is_primary="false")
    out = p.to_dict()
    assert "SECRETVALUE" not in str(out)
    assert "victim@example.com" not in str(out)
    assert out["directory"] in ("", None) or ".." not in out["directory"]
    s = ChromeProfileSelection(mode="bogus", explicit_fallback="false",
                               detail="token=SECRETVALUE")
    sout = s.to_dict()
    assert "SECRETVALUE" not in str(sout)
    assert "primary" not in s.label.lower() or \
        "unknown" in s.label.lower()


def test_profiles_selection_udd_mismatch_and_apply_atomic(tmp_path):
    from friday.actions.chrome_profiles import (
        ChromeProfile, ChromeProfileError, ChromeProfileSelection,
        apply_selection_to_settings, selection_from_settings)
    prof = ChromeProfile("Profile 1", "Work", str(tmp_path / "other"),
                         is_primary=False)
    with pytest.raises(ChromeProfileError):
        selection_from_settings(
            {"browser.chrome_profile_mode": "selected",
             "browser.chrome_profile_directory": "Profile 1"},
            user_data_dir=str(tmp_path / "real"), profiles=[prof])
    settings = {"background.dedicated_chrome_enabled": True,
                "browser.chrome_profile_mode": "primary"}
    before = dict(settings)
    with pytest.raises(ChromeProfileError):
        apply_selection_to_settings(
            settings, ChromeProfileSelection(mode="bogus"))
    assert settings == before
    with pytest.raises(ChromeProfileError):
        apply_selection_to_settings(
            settings, ChromeProfileSelection(mode="primary",
                                             profile=None))
    assert settings == before


def test_profiles_verify_brand_past_truncation_and_types():
    from friday.actions.chrome_profiles import (
        ChromeProfileError, verify_cdp_is_real_chrome)
    payload = {"Browser": "Chrome/120 " + "x" * 300 + " Chromium",
               "User-Agent": "Mozilla Chrome/120"}
    with pytest.raises(ChromeProfileError):
        verify_cdp_is_real_chrome(
            "http://127.0.0.1:9222", opener=lambda url, t: payload)
    payload2 = {"Browser": ["Chrome/120"], "User-Agent": "x"}
    with pytest.raises(ChromeProfileError):
        verify_cdp_is_real_chrome(
            "http://127.0.0.1:9222", opener=lambda url, t: payload2)
    payload3 = {"Browser": "Chrome/120",
                "User-Agent": "Mozilla Electron/28 Chrome/120"}
    with pytest.raises(ChromeProfileError):
        verify_cdp_is_real_chrome(
            "http://127.0.0.1:9222", opener=lambda url, t: payload3)


def test_profiles_launch_args_chromium_udd_and_private_start(
        tmp_path):
    from friday.actions.chrome_profiles import (
        ChromeProfile, ChromeProfileError, ChromeProfileSelection,
        real_chrome_launch_args)
    exe = tmp_path / "chrome"
    exe.write_text("x", encoding="utf-8")
    prof = ChromeProfile("Default", "A", "/home/u/.config/chromium",
                         is_primary=True)
    sel = ChromeProfileSelection(
        mode="primary", profile=prof,
        user_data_dir="/home/u/.config/chromium")
    with pytest.raises(ChromeProfileError):
        real_chrome_launch_args(str(exe), sel)
    prof2 = ChromeProfile("Default", "A", str(tmp_path),
                          is_primary=True)
    sel2 = ChromeProfileSelection(mode="primary", profile=prof2,
                                  user_data_dir=str(tmp_path))
    with pytest.raises(ChromeProfileError):
        real_chrome_launch_args(
            str(exe), sel2,
            start_url="http://169.254.169.254/latest/")
    with pytest.raises(ChromeProfileError):
        real_chrome_launch_args(str(exe), sel2,
                                debugging_port=10 ** 5000)


def test_profiles_devtools_ws_path_shape(tmp_path):
    from friday.actions.chrome_profiles import devtools_active_port
    (tmp_path / "DevToolsActivePort").write_text(
        "9222\n/devtools/browser/abc?token=SECRET\n", encoding="utf-8")
    assert devtools_active_port(str(tmp_path)) is None
    (tmp_path / "DevToolsActivePort").write_text(
        "9222\n/devtools/browser/abc\x7f\n", encoding="utf-8")
    assert devtools_active_port(str(tmp_path)) is None


def test_browser_explicit_failure_action_verbs_and_codes():
    from friday.actions.primitives import _explicit_failure
    for key in ("landed", "clicked", "submitted", "sent", "handled",
                "navigated", "typed", "uploaded", "downloaded"):
        assert _explicit_failure({"ok": True, key: False}), key
        assert _explicit_failure({"ok": True, key: "false"}), key
    assert _explicit_failure({"ok": True, "errors": "boom"})
    assert _explicit_failure({"ok": True, "error_code": "500"})
    assert _explicit_failure({"ok": True, "exit_code": "1"})
    for status in ("not_found", "unavailable", "offline",
                   "disconnected", "missing", "stale"):
        assert _explicit_failure({"ok": True, "status": status}), status
    obj = types.SimpleNamespace(ok=True, done=False)
    assert _explicit_failure(obj)
    obj2 = types.SimpleNamespace(ok=True, landed=False)
    assert _explicit_failure(obj2)
    # pinned: verified/settled False is landed-unknown success
    assert _explicit_failure({"ok": True, "verified": False}) is None

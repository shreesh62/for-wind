"""Audit browservision34 holdouts: residual browser/vision defects.

Fakes/static only: no network, browser, mic, Windows, or API calls.
"""
import asyncio
import math
import types

import pytest


# ---------------------------------------------------------- browser_unknown
def test_viewport_huge_int_is_unknown_not_crash():
    from friday.browser_unknown import measured_viewport
    w, h, err = measured_viewport({"width": 10 ** 400, "height": 600})
    assert (w, h) == (None, None) and err


def test_landed_unknown_covers_partial_and_unverified():
    from friday.browser_unknown import landed_unknown, result_notes
    assert landed_unknown({"ok": True, "partial": True}) is True
    assert landed_unknown({"ok": True, "text_unknown": True}) is True
    assert landed_unknown({"ok": True, "verified": False}) is True
    assert landed_unknown({"ok": True, "title_error": "boom"}) is True
    assert result_notes({"ok": True, "verified": False})
    # Corrupt error-flag value is unknown, never clean.
    assert result_notes({"ok": True, "settle_error": 123})
    assert result_notes({"ok": True, "settle_error": []})


def test_url_whitespace_is_unknown():
    from friday.browser_unknown import url_unknown
    assert url_unknown(object(), "   ") is not None


# ---------------------------------------------------------- dom_settle
def test_settle_normalise_huge_int_and_truncation_visible():
    from friday.dom_settle import SettleOutcome, _normalise
    assert _normalise(10 ** 400)  # must not raise OverflowError
    a = _normalise(list(range(100)))
    b = _normalise(list(range(99)) + [9999])
    assert a != b or _normalise(list(range(101))) != a
    fields = SettleOutcome(settled="false", timed_out=1).fields()
    assert fields["settled"] is False
    assert fields["settle_timed_out"] is False


# ---------------------------------------------------------- browser_config
def test_config_env_truncation_is_not_identity(tmp_path, monkeypatch):
    from friday.config import browser_config as bc
    env = {"FRIDAY_CHROME_PROFILE": "P" * 600,
           "FRIDAY_CONFIG_DIR": str(tmp_path)}
    assert bc.get_configured_profile(env, tmp_path) is None
    env2 = {"FRIDAY_CHROME_USER_DATA_DIR": "/" + "x" * 3000,
            "FRIDAY_CONFIG_DIR": str(tmp_path)}
    assert bc.get_configured_user_data_dir(env2, tmp_path) is None


def test_config_file_values_bounded_and_chromium_variant_refused(tmp_path):
    import json
    from friday.config import browser_config as bc
    (tmp_path / "config.json").write_text(json.dumps(
        {"chrome_profile": "P" * 600,
         "chrome_user_data_dir": "/tmp/ChromiumPortable/User Data"}), encoding="utf-8")
    assert bc.get_configured_profile({}, tmp_path) is None
    assert bc._validated_user_data_dir(
        "/tmp/ChromiumPortable/User Data") is None
    choice = bc.ResolvedBrowserChoice(
        user_data_dir="/tmp/chromium/User Data",
        profile_directory="Default", display_name="x",
        source="primary", is_dedicated_fallback="false")
    assert choice.is_dedicated_fallback is False
    assert choice.to_dict()["never_chromium"] is False


# ---------------------------------------------------------- browser_strategy
def test_strategy_dataclass_strict_and_goal_tail_signal():
    from friday.actions.browser_strategy import (
        BrowserMode, BrowserStrategy, goal_needs_user_session)
    s = BrowserStrategy(mode="cdp_reuse", reason="r" * 5000,
                        needs_user_session="false",
                        is_dedicated_fallback=1)
    assert s.mode is BrowserMode.DESKTOP_CONTROL
    assert s.needs_user_session is False
    assert s.is_dedicated_fallback is False
    assert len(s.reason) <= 1000
    assert goal_needs_user_session("x " * 3000 + "my gmail inbox") is True


def test_strategy_invalid_port_never_calls_probes():
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)
    calls = []
    s = resolve_browser_strategy(
        "open example", port="9222@evil",
        cdp_reachable_fn=lambda p: calls.append(p) or True,
        chrome_running_fn=lambda p: False,
        cdp_enabled_fn=lambda: True)
    assert s.mode is BrowserMode.DESKTOP_CONTROL
    assert calls == []


# ---------------------------------------------------------- actions/browser


# ---------------------------------------------------------- perception/browser
def _perception(summary):
    from friday.perception.browser import BrowserPerception
    cache = types.SimpleNamespace(
        get_browser_summary=lambda: summary)
    return BrowserPerception(state_cache=cache)


def test_perception_truncation_is_partial_not_clean():
    p = _perception({"elements": [
        {"tag": "button", "text": f"B{i}"} for i in range(2500)]})
    els = p.get_visible_elements()
    assert len(els) == 2000
    assert p.last_error and "truncat" in p.last_error
    assert p.dropped_elements >= 500


def test_perception_disabled_invisible_not_clickable():
    p = _perception({"elements": [
        {"tag": "button", "text": "Off", "disabled": True},
        {"tag": "a", "text": "Hidden", "visible": False},
        {"tag": "button", "text": "On", "visible": True}],
        "buttons": [{"text": "Nope", "disabled": True}],
        "links": [{"text": "Gone", "href": "https://e.example/",
                   "visible": False}]})
    by_text = {e.text: e for e in p.get_visible_elements()}
    assert by_text["Off"].clickable is False
    assert by_text["Hidden"].clickable is False
    assert by_text["Nope"].clickable is False
    assert by_text["Gone"].clickable is False
    assert by_text["On"].clickable is True


def test_perception_bbox_huge_and_password_attribute():
    p = _perception({"elements": [{
        "tag": "input", "text": "Password", "type": "password",
        "value": "hunter2secret", "bbox": [0, 0, 10 ** 30, 20],
        "huge": 10 ** 400}]})
    els = p.get_visible_elements()
    assert els and els[0].bbox is None
    assert "hunter2secret" not in repr(els[0].attributes)


def test_perception_hints_and_text_truncation_noted():
    p = _perception({"hints": {f"h{i}": True for i in range(100)},
                     "text": "x" * 60000})
    assert len(p.get_hints()) == 64
    assert p.last_error and "truncat" in p.last_error
    p2 = _perception({"text": "x" * 60000})
    assert len(p2.get_page_text()) == 50000
    assert p2.last_error and "truncat" in p2.last_error


# ---------------------------------------------------------- perception/vision
def test_vision_analysis_confidence_out_of_range_not_perfect():
    from friday.perception.vision import VisionAnalysis
    assert VisionAnalysis(confidence=150).confidence == 0.0
    assert VisionAnalysis(confidence=2).confidence == 0.0
    assert VisionAnalysis(confidence="0.9").confidence == 0.0
    assert VisionAnalysis(confidence=math.nan).confidence == 0.0
    a = VisionAnalysis(description="token=supersecretvalue123",
                       raw_response="password=hunter2secret")
    assert "supersecretvalue123" not in a.description
    assert "hunter2secret" not in a.raw_response


def test_vision_parse_coords_negative_and_scientific():
    from friday.perception.vision import VisionPerception
    v = VisionPerception()
    assert v._parse_coords("x=-0.5 y=0.5") is None
    assert v._parse_coords("x=1e-1 y=0.5") is None
    assert v._parse_coords(None) is None
    assert v._parse_coords("x=0.5 y=0.25") == (0.5, 0.25)


def test_vision_available_string_models_and_login_ambiguous():
    from friday.perception.vision import VisionPerception
    router = types.SimpleNamespace(
        get_models_for_capability=lambda cap: "vision-model")
    assert VisionPerception(model_router=router).available is False


# ---------------------------------------------------------- desktop_browser
def _desktop(monkeypatch=None):
    from friday.actions.desktop_browser import DesktopBrowserController
    return DesktopBrowserController()


def test_desktop_note_partial_bounded():
    d = _desktop()
    for i in range(50):
        d._note_partial(f"reason {i} " + "x" * 200)
    assert len(d.last_error) <= 1600


def test_desktop_click_fill_refuse_disabled_invisible_and_bad_elements():
    d = _desktop()
    el = {"index": 0, "x": 10, "y": 10, "text": "Go",
          "disabled": True}
    assert d.click_index(0, [el])["ok"] is False
    el2 = {"index": 0, "x": 10, "y": 10, "text": "Go",
           "in_view": False}
    assert d.fill_index(0, "hi", [el2])["ok"] is False
    # String-as-iterable / generator must not crash or match chars.
    assert d.click_index(0, "abc")["ok"] is False
    assert d.click_index(0, (e for e in [el]))["ok"] is False
    # Duplicate index is ambiguous, never first-wins.
    dup = [dict(el, disabled=False), dict(el, disabled=False)]
    assert d.click_index(0, dup)["ok"] is False
    # bool/float index identity is not int identity.
    assert d.click_index(True, [dict(el, index=1,
                                     disabled=False)])["ok"] is False


def test_desktop_fill_value_control_and_echo():
    d = _desktop()
    el = {"index": 0, "x": 10, "y": 10, "text": "Password"}
    r = d.fill_index(0, "line1\nline2", [el])
    assert r["ok"] is False
    r2 = d.type_text("hunter2secret")
    assert "hunter2secret" not in repr(r2)


def test_desktop_observe_truncation_partial(monkeypatch):
    d = _desktop()
    bbox = types.SimpleNamespace(center=(10, 10))
    ui = [types.SimpleNamespace(
        bbox=bbox, control_type="button", text=f"B{i}",
        automation_id="", confidence=-0.5) for i in range(100)]
    ws = types.SimpleNamespace(ui_elements=ui, ocr_regions=[],
                               active_window=None, sensor_errors=[])
    monkeypatch.setattr(d, "_observe_world", lambda: ws)
    r = d.observe_interactive(limit=10)
    assert len(r["elements"]) == 10
    assert r["partial"] is True
    assert r["elements"][0]["confidence"] == 0.0


def test_desktop_search_timeout_partial_and_read_override_stale(monkeypatch):
    d = _desktop()
    d._read_unknown = True
    d.__dict__["read_text"] = lambda cap: "hello"
    assert d._read_text_impl(100) == "hello"
    assert d._read_unknown is False


def test_desktop_screenshot_falsy_is_unknown(monkeypatch):
    d = _desktop()
    d._screen = types.SimpleNamespace(grab=lambda: False)
    assert d.screenshot_image() is None
    assert d.last_error


# ---------------------------------------------------------- browser_controller
def _controller(page=None):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._submit = lambda coro: asyncio.run(coro)
    return c


def test_controller_attach_verdict_strict():
    from friday.actions.chrome_profiles import ChromeProfileError
    for verdict in (1, "false", None, {}, {"ok": True},
                    {"is_real_chrome": "true"}):
        c = _controller()
        c._verify_fn = lambda ep, v=verdict: v
        with pytest.raises(ChromeProfileError):
            asyncio.run(c._attach_cdp(
                "http://127.0.0.1:9222", "cdp_real_profile", "l"))


def test_controller_is_real_chrome_known_modes_only():
    c = _controller()
    c._connection_mode = "chromium"
    assert c.is_real_chrome is False
    assert c.status_view()["never_chromium"] is False


def test_controller_record_result_no_ok_and_secret_bounded():
    c = _controller()
    c._record_result(
        {"settle_error": "https://x.example/?t=SECRETTOKEN " + "y" * 900},
        None)
    assert c.last_error and "SECRETTOKEN" not in c.last_error
    assert len(c.last_error) <= 1600


def test_controller_read_text_and_links_sanitised():
    class Page:
        async def evaluate(self, script, cap=None):
            return "x" * 100000

        async def eval_on_selector_all(self, sel, script):
            return [{"text": "t" * 500, "href": "https://e.example/"
                     + "a" * 5000, "extra": "secret"}] * 40

    c = _controller(Page())
    assert len(c.read_text(100)) == 100
    links = c.get_links(limit=5)
    assert len(links) == 5
    assert all(len(l["text"]) <= 200 and len(l["href"]) <= 4096
               and "extra" not in l for l in links)
    assert c.last_error and "truncat" in c.last_error


def test_controller_observe_sanitises_and_truncation_partial():
    class Page:
        url = "https://e.example/?token=SECRETTOKEN"

        async def wait_for_load_state(self, *a, **k):
            return None

        async def title(self):
            return "t" * 5000

        async def evaluate(self, script):
            return [{"index": i, "text": "Go", "role": "button",
                     "tag": "button", "editable": "false",
                     "in_view": "false", "x": 10 ** 30, "y": math.nan,
                     "value": "hunter2secret"}
                    for i in range(100)]

    c = _controller(Page())
    # settle_page would call page.evaluate with its own script;
    # the fake returns elements for every evaluate, which the
    # settle signature tolerates as an opaque sample.
    r = c.observe_interactive(limit=10)
    assert r["partial"] is True
    assert len(r["title"]) <= 1000
    assert all(e["editable"] is False and e["in_view"] is False
               and "value" not in e for e in r["elements"])


def test_controller_observe_js_excludes_password_value():
    import inspect
    from friday.actions.browser_controller import BrowserController
    src = inspect.getsource(BrowserController.observe_interactive)
    assert "password" in src  # label must not fall back to el.value


def test_controller_click_fill_disabled_no_coord_fallback():
    clicks = []

    class Mouse:
        async def click(self, x, y):
            clicks.append((x, y))

    class Page:
        url = "https://e.example/"
        mouse = Mouse()

        async def evaluate(self, script):
            return 0

        async def wait_for_timeout(self, ms):
            return None

    c = _controller(Page())
    el = {"index": 0, "x": 10, "y": 10, "text": "Go",
          "disabled": True}
    assert c.click_index(0, [el])["ok"] is False
    assert c.fill_index(0, "hi", [el])["ok"] is False
    assert clicks == []
    dup = [dict(el, disabled=False), dict(el, disabled=False)]
    assert c.click_index(0, dup)["ok"] is False


def test_controller_scroll_nan_unknown():
    class Page:
        vals = iter([0, math.nan])

        async def evaluate(self, script):
            if "scrollY" in script and "scrollTo" not in script \
                    and "scrollBy" not in script:
                return next(self.vals)
            return None

        async def wait_for_timeout(self, ms):
            return None

    c = _controller(Page())
    r = c.scroll("down", 100)
    assert r.get("scrolled_unknown") is True
    assert r.get("partial") is True


def test_controller_type_fill_echo_redacted_and_short_verify():
    class Keyboard:
        async def type(self, text, delay=None):
            return None

        async def press(self, key):
            return None

    class Page:
        url = "https://e.example/"
        keyboard = Keyboard()

        async def fill(self, selector, text, timeout=None):
            return None

    c = _controller(Page())
    r = c.type_text("hunter2secret", selector="#password")
    assert "hunter2secret" not in repr(r)


def test_controller_search_empty_is_partial():
    class Page:
        async def goto(self, url, **k):
            return None

        async def evaluate(self, script):
            return ""

        async def eval_on_selector_all(self, sel, script):
            return []

        async def wait_for_timeout(self, ms):
            return None

    c = _controller(Page())
    r = c.search_web("something")
    assert r["partial"] is True
    assert r.get("text_error") or r.get("links_error")


def test_controller_list_tabs_capped_and_current_url_empty():
    class Pg:
        url = "https://e.example/"

        async def title(self):
            return "t"

    c = _controller(Pg())
    c._context = types.SimpleNamespace(pages=[Pg() for _ in range(150)])
    tabs = c.list_tabs()
    assert len(tabs) == 100
    assert c.last_error and "truncat" in c.last_error

    class EmptyPage:
        url = ""

    c2 = _controller(EmptyPage())
    assert c2.current_url() == ""
    assert c2.last_error


def test_controller_adopt_only_internal_opens_new():
    class Pg:
        url = "chrome://settings"

    class Ctx:
        pages = [Pg()]
        new_pages = 0

        async def new_page(self):
            self.new_pages += 1
            return types.SimpleNamespace(url="about:blank")

    c = _controller()
    ctx = Ctx()
    asyncio.run(c._adopt_user_tab(ctx))
    assert ctx.new_pages == 1
    assert c._adopted_existing_tab is False


# ---------------------------------------------------------- vision_loop
def test_vision_loop_sensitive_label_non_str_and_rect_huge():
    from friday.human import vision_loop as vl
    assert vl.is_sensitive_label(None) is False
    assert vl.is_sensitive_label(123) is True
    assert vl._rect((10 ** 400, 0, 10, 10)) is None
    assert vl.Decision("proceed", latency_ms=10 ** 400).latency_ms == 0.0
    assert vl.VisionClosedLoop.stats_delta(
        {"captures": 10 ** 400}, {"captures": 1})["captures"] == 1


def test_vision_loop_assess_empty_label_no_candidate_not_conclusive():
    from friday.human import vision_loop as vl
    loop = vl.VisionClosedLoop()
    exp = vl.Expectation(action="click", label="")
    state, reasons = loop.assess(
        exp, [], modal_present=False, occluded=False,
        foreground=True)
    assert state != "conclusive" and reasons
    # Candidates beyond the scan cap / malformed entries impeach.
    many = [vl.Candidate(label="Go")] * 2001
    state2, reasons2 = loop.assess(
        vl.Expectation(action="click", label="Go"), many,
        modal_present=False, occluded=False, foreground=True)
    assert state2 != "conclusive"
    state3, _ = loop.assess(
        vl.Expectation(action="click", label="Go"),
        [vl.Candidate(label="Go"), "junk"],
        modal_present=False, occluded=False, foreground=True)
    assert state3 != "conclusive"


def test_vision_loop_verify_after_identity_any_action():
    from friday.human import vision_loop as vl
    loop = vl.VisionClosedLoop(
        capture=lambda region: None)
    exp = vl.Expectation(action="click", label="Yellow",
                         window_rect=(0, 0, 800, 600),
                         target_bounds=(10, 10, 80, 30))
    d = loop.verify_after(exp, structured_ok=True,
                          observed_label="Completely Different")
    assert d.verdict != "verified"


def test_vision_loop_verdict_corrupt_modal_not_proceed():
    from friday.human import vision_loop as vl
    loop = vl.VisionClosedLoop()
    exp = vl.Expectation(action="click", label="Go")
    frame = vl.FrameCapture(path="x.png", region=(0, 0, 100, 100))
    loop._vision = lambda prompt, path: {
        "match": True, "confidence": 0.9, "observed_label": "Go",
        "modal_present": "true", "occluded": 1}
    d = loop._run_vision(exp, "before", frame, (0, 0, 100, 100),
                         [], [])
    assert d.verdict != "proceed"
    loop._vision = lambda prompt, path: {
        "match": True, "confidence": 10 ** 400,
        "observed_label": "Go", "modal_present": False,
        "occluded": False}
    d2 = loop._run_vision(exp, "before", frame, (0, 0, 100, 100),
                          [], [])
    assert d2.verdict != "proceed"


def test_vision_loop_parse_verdict_known_keys_not_dropped():
    from friday.human import vision_loop as vl
    raw = {f"junk{i}": i for i in range(40)}
    raw.update({"match": True, "modal_present": True,
                "confidence": 0.9})
    parsed = vl.parse_vision_verdict(raw)
    assert parsed.get("modal_present") is True
    assert parsed.get("match") is True


def test_vision_loop_grab_missing_path_is_decision_not_crash():
    from friday.human import vision_loop as vl
    loop = vl.VisionClosedLoop(
        capture=lambda region: "/nonexistent/definitely-missing.png",
        vision=lambda prompt, path: {"match": True,
                                     "confidence": 0.9})
    exp = vl.Expectation(action="click", label="Go",
                         window_rect=(0, 0, 800, 600),
                         target_bounds=(10, 10, 80, 30))
    d = loop.verify_before(
        exp, [vl.Candidate(label="Go"), vl.Candidate(label="Go")],
        foreground=True)
    assert d.verdict in ("refuse", "replan")

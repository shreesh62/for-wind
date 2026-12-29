"""Audit browservision43 holdouts: smallest-residual defects.

Fakes/static only: no network, browser, mic, Windows, or API calls.
"""
import asyncio


def _controller(page=None):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._submit = lambda coro: asyncio.run(coro)
    return c


class _Loc:
    def __init__(self, count):
        self._count = count

    @property
    def first(self):
        return self

    async def count(self):
        return self._count


# --- browser_unknown -------------------------------------------------

def test_bounded_note_userinfo_at_in_password():
    from friday.browser_unknown import _bounded_note
    out = _bounded_note("https://user:p@ssw0rd@host.example/x?token=abc")
    assert "ssw0rd" not in out and "abc" not in out


def test_bounded_note_unc_home_path():
    from friday.browser_unknown import _bounded_note
    out = _bounded_note(r"\\server\share\Users\shreesh\secret.txt")
    assert "shreesh" not in out


def test_measured_viewport_truncated_status():
    from friday.browser_unknown import measured_viewport
    assert measured_viewport(
        {"width": 800, "height": 600, "truncated": True})[2]
    assert measured_viewport(
        {"width": 800, "height": 600, "status": "failed"})[2]
    assert measured_viewport({"width": 800, "height": 600})[:2] == (800, 600)


def test_result_notes_contradictory_flags():
    from friday.browser_unknown import landed_unknown, result_notes
    assert result_notes({"ok": "false"})
    assert result_notes({"ok": True, "captcha": True})
    assert result_notes({"ok": True, "complete": False})
    assert result_notes({"ok": True, "status": "cancelled"})
    assert result_notes({"verified": False})
    # duplicate evidence is one note
    notes = result_notes({"ok": True, "error": "x", "settle_error": "x"})
    assert len(notes) == len(set(notes))
    assert landed_unknown({"ok": "true", "settle_error": "x"}) is True
    assert landed_unknown({"ok": "false", "settle_error": "x"}) is False


# --- dom_settle --------------------------------------------------------

def test_settle_fields_corrupt_flags_not_settled():
    from friday.dom_settle import SettleOutcome
    assert SettleOutcome(settled=True, timed_out="true").fields(
    )["settled"] is False
    assert SettleOutcome(settled=True, error=[]).fields(
    )["settled"] is False
    assert SettleOutcome(settled=True, attempts=3,
                         samples=3).fields()["settled"] is True


def test_settle_signature_surrogate_distinct():
    from friday.dom_settle import _normalise
    a = "x" * 600 + "\ud800"
    b = "x" * 600 + "\ud801"
    assert _normalise(a) != _normalise(b)


# --- perception/vision -------------------------------------------------

class _Router:
    def __init__(self, resp):
        self.resp = resp

    def get_models_for_capability(self, cap):
        return [object()]

    async def complete(self, *a, **k):
        return self.resp


def _shot():
    from PIL import Image

    class Shot:
        image = Image.new("RGB", (10, 10))
    return Shot()


def test_vision_locate_failed_response_not_coords():
    from friday.perception.vision import VisionPerception

    class Resp:
        text = "x=0.5 y=0.5"
        ok = "false"
        truncated = "true"
        error = None
    vp = VisionPerception(_Router(Resp()))
    assert asyncio.run(vp.locate_element(_shot(), "Send")) is None


def test_vision_analyze_success_false_not_confident():
    from friday.perception.vision import VisionPerception

    class Resp:
        text = "APP: browser | SCREEN: login | DESC: sign in"
        success = False
        error = None
    analysis = asyncio.run(VisionPerception(_Router(Resp())).analyze(_shot()))
    assert analysis.error and analysis.confidence == 0.0
    assert analysis.is_login is False


def test_vision_loginless_not_login():
    from friday.perception.vision import VisionPerception
    a = VisionPerception()._parse_response(
        "APP: browser | SCREEN: content | DESC: loginless errorless page")
    assert a.is_login is False and a.is_error is False


def test_vision_identify_app_truncated_name_unknown():
    from friday.perception.vision import VisionPerception

    class Resp:
        text = "A" * 80
        ok = True
        error = None
    vp = VisionPerception(_Router(Resp()))
    assert asyncio.run(vp.identify_app(_shot())) == ""
    assert vp.last_error


# --- perception/browser ------------------------------------------------

def test_safe_attrs_pin_and_key_secret():
    from friday.perception.browser import _safe_attrs
    out = _safe_attrs({"pin": "1234", "password=hunter2": "x",
                       "href": "https://user:pass@h.example/?token=abc"})
    assert "1234" not in str(out)
    assert "hunter2" not in str(out)
    assert "pass@" not in str(out) and "token=abc" not in str(out)


def test_summary_failure_variants_partial():
    from friday.perception.browser import BrowserPerception

    class Cache:
        def get_browser_summary(self):
            return {"ok": "false", "truncated": "true",
                    "status": "failed", "url": "https://x.example/",
                    "elements": []}
    bp = BrowserPerception(Cache())
    bp.get_visible_elements()
    assert bp.last_error


def test_summary_whitespace_url_unknown():
    from friday.perception.browser import BrowserPerception

    class Cache:
        def get_browser_summary(self):
            return {"url": "   ", "elements": []}
    bp = BrowserPerception(Cache())
    assert bp.get_current_url() is None and bp.last_error


def test_dom_element_bbox_subpixel_and_label_cap():
    from friday.perception.browser import BrowserPerception

    class Cache:
        def get_browser_summary(self):
            return {"elements": [{"tag": "button", "text": "x" * 900,
                                  "bbox": [0, 0, 0.5, 10]}]}
    bp = BrowserPerception(Cache())
    els = bp.get_visible_elements()
    assert els and els[0].bbox is None and len(els[0].text) <= 300
    assert bp.last_error


def test_section_malformed_primary_uses_fallback():
    from friday.perception.browser import BrowserPerception

    class Cache:
        def get_browser_summary(self):
            return {"elements": "junk",
                    "dom_elements": [{"tag": "button", "text": "Go"}]}
    bp = BrowserPerception(Cache())
    assert [e.text for e in bp.get_visible_elements()] == ["Go"]
    assert bp.last_error


# --- strategy ------------------------------------------------------------

def test_strategy_corrupt_configured_missing_desktop(monkeypatch):
    import friday.config.browser_config as cfg
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)

    class Choice:
        configured_missing = "true"
        is_dedicated_fallback = False
        display_name = "X"
        label = "x"
        profile_directory = "Profile 1"
        user_data_dir = "/tmp/x"
    monkeypatch.setattr(cfg, "resolve_browser_choice",
                        lambda **k: Choice())
    s = resolve_browser_strategy(
        "open page", cdp_enabled_fn=lambda: True,
        cdp_reachable_fn=lambda p: True,
        chrome_running_fn=lambda p: False)
    assert s.mode is BrowserMode.DESKTOP_CONTROL


def test_strategy_raising_choice_attr_never_raises(monkeypatch):
    import friday.config.browser_config as cfg
    from friday.actions.browser_strategy import resolve_browser_strategy

    class Choice:
        configured_missing = False
        is_dedicated_fallback = False

        @property
        def display_name(self):
            raise RuntimeError("boom")

        @property
        def label(self):
            raise RuntimeError("boom")
    monkeypatch.setattr(cfg, "resolve_browser_choice",
                        lambda **k: Choice())
    s = resolve_browser_strategy("open page",
                                 cdp_enabled_fn=lambda: False)
    assert s.profile_display_name is None


# --- actions/browser -----------------------------------------------------


# --- config --------------------------------------------------------------

def test_config_duplicate_keys_corrupt(tmp_path):
    from friday.config import browser_config as bc
    (tmp_path / "config.json").write_text(
        '{"chrome_profile":"Profile 1","chrome_profile":"Profile 2"}', encoding="utf-8")
    assert bc.get_configured_profile({}, str(tmp_path)) is None
    choice = bc.resolve_browser_choice(environ={}, config_dir=str(tmp_path))
    assert choice.configured_missing is True


def test_config_email_masked_star_bypass():
    from friday.config.browser_config import ResolvedBrowserChoice
    out = ResolvedBrowserChoice(
        None, None, None, "primary",
        email_masked="victim@example.com*").to_dict()
    assert "victim" not in out["email_masked"]
    out2 = ResolvedBrowserChoice(
        None, "../evil", None, "primary").to_dict()
    assert out2["profile_directory"] is None


# --- controller ------------------------------------------------------------

def test_landed_echo_pin_pwd():
    from friday.actions.browser_controller import _landed_echo
    assert _landed_echo("1234", {"name": "pin", "type": "text"}) == "[redacted]"
    assert _landed_echo("1234", {"name": "pwd"}) == "[redacted]"
    assert _landed_echo("hello", {"name": "search"}) == "hello"


def test_record_result_list_failure_not_clean():
    c = _controller()
    c._error = "prior"
    c._record_result([{"ok": False, "error": "boom"}], "prior")
    assert c._error and "boom" in c._error
    c._error = "prior"
    c._record_result(0, "prior")
    assert c._error


def test_dialog_accept_keeps_prior_error():
    c = _controller()
    c._error = "prior failure"

    class Dialog:
        type = "alert"
        message = "hi"

        async def accept(self):
            pass

    class Page:
        def on(self, name, fn):
            self.fn = fn
    page = Page()
    c._attach_dialog_handler(page)
    asyncio.run(page.fn(Dialog()))
    assert c._error == "prior failure"
    assert c._last_dialog["handled"] is True


def test_locate_ambiguous_selector_no_weaker_match():
    class Page:
        def locator(self, sel):
            return _Loc(2)

        def get_by_text(self, text, exact=False):
            return _Loc(1)
    c = _controller(Page())
    loc, err = asyncio.run(c._locate(
        {"selector": "#dup", "text": "Send", "tag": "button"}))
    assert loc is None and "ambiguous" in err


def test_locate_truncated_label_no_text_identity():
    class Page:
        def get_by_text(self, text, exact=False):
            return _Loc(1)
    c = _controller(Page())
    loc, err = asyncio.run(c._locate(
        {"selector": "", "text": "Send mon", "tag": "button",
         "truncated_label": True}))
    assert loc is None and "truncated" in err


def test_type_text_whitespace_selector_ignored_flag():
    class Keyboard:
        async def type(self, text):
            pass

    class Page:
        keyboard = Keyboard()
    c = _controller(Page())
    result = c.type_text("hello", selector="   ")
    assert result["ok"] is True
    assert result["selector_ignored"] is True


def test_observe_duplicate_index_dropped():
    class Page:
        url = "https://example.com/"

        async def wait_for_load_state(self, *a, **k):
            pass

        async def title(self):
            return "t"

        async def evaluate(self, script, *a):
            return [{"index": 0, "text": "Go", "role": "button",
                     "tag": "button", "selector": "", "editable": False,
                     "in_view": True, "disabled": False,
                     "visible": True, "truncated_label": False,
                     "x": 1, "y": 2},
                    {"index": 0, "text": "Go again", "role": "button",
                     "tag": "button", "selector": "", "editable": False,
                     "in_view": True, "disabled": False,
                     "visible": True, "truncated_label": False,
                     "x": 3, "y": 4}]
    c = _controller(Page())
    # settle_page would call page.evaluate with its own script;
    # stub it via a page whose evaluate returns elements only
    # for the observe script is complex, so patch settle.
    import friday.actions.browser_controller as bc
    orig = bc.settle_page

    async def fake_settle(page, timeout, kind="dom"):
        from friday.dom_settle import SettleOutcome
        return SettleOutcome(settled=True)
    bc.settle_page = fake_settle
    try:
        result = c.observe_interactive()
    finally:
        bc.settle_page = orig
    assert len(result["elements"]) == 1
    assert result["dropped_elements"] == 1
    assert result["partial"] is True


def test_press_url_capped_partial():
    class Keyboard:
        async def press(self, key):
            pass

    class Page:
        keyboard = Keyboard()
        url = "https://example.com/" + "x" * 5000

        async def wait_for_load_state(self, *a, **k):
            pass
    import friday.actions.browser_controller as bc
    orig = bc.settle_page

    async def fake_settle(page, timeout, kind="dom"):
        from friday.dom_settle import SettleOutcome
        return SettleOutcome(settled=True)
    bc.settle_page = fake_settle
    try:
        result = _controller(Page()).press("Enter")
    finally:
        bc.settle_page = orig
    assert len(result["url"]) <= 4096
    assert result["partial"] is True


def test_upload_generator_bounded():
    c = _controller()
    consumed = []

    def gen():
        for i in range(100000):
            consumed.append(i)
            yield f"/tmp/f{i}"
    result = c.upload_file(gen())
    assert result["ok"] is False  # too many
    assert len(consumed) <= 21  # never materialised unbounded


# --- desktop ---------------------------------------------------------------

def test_desktop_available_probe_keeps_error(monkeypatch):
    import sys
    import types
    from friday.actions.desktop_browser import DesktopBrowserController
    monkeypatch.setitem(sys.modules, "pyautogui", types.ModuleType("pyautogui"))
    d = DesktopBrowserController()
    d._last_error = "prior failure"
    assert d.available is True
    assert d._last_error == "prior failure"


def test_desktop_poll_changed_past_prefix():
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    before = "x" * 900 + "A"
    d.read_text = lambda cap: "x" * 900 + "B"
    outcome, after = d._poll_text_changed_stable(
        before, timeout_s=0.3, interval_s=0.01)
    assert outcome.stable is True
    # Unchanged long text is not a change (prefix-truncation
    # must not fabricate one either).
    d.read_text = lambda cap: before
    outcome2, _ = d._poll_text_changed_stable(
        before, timeout_s=0.2, interval_s=0.01)
    assert outcome2.stable is False


def test_desktop_read_cap_zero_unknown():
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d.read_text = lambda cap: "hello"
    # _read_text_impl override path
    assert d._read_text_impl(0) == ""
    assert d._read_unknown is True


def test_desktop_search_links_partial(monkeypatch):
    import sys
    import types
    from friday.actions.desktop_browser import DesktopBrowserController
    fake = types.ModuleType("pyautogui")
    fake.hotkey = lambda *a: None
    fake.typewrite = lambda *a, **k: None
    fake.press = lambda *a: None
    fake.getActiveWindow = lambda: None
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    d = DesktopBrowserController()
    d._started = True
    d.read_text = lambda cap: "results text longer than query here"
    result = d.search_web("query")
    assert result["partial"] is True
    assert result["links_error"]


def test_desktop_viewport_dpr_partial():
    import sys
    import types
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d._window = type("W", (), {"width": 800, "height": 600})()
    # viewport_size imports pyautogui first; stub it
    import unittest.mock as mock
    with mock.patch.dict(sys.modules,
                         {"pyautogui": types.ModuleType("pyautogui")}):
        result = d.viewport_size()
    assert result["ok"] is True and result["partial"] is True


# --- vision_loop -------------------------------------------------------------

def test_sensitive_label_unicode_and_new_words():
    from friday.human.vision_loop import is_sensitive_label
    assert is_sensitive_label("ｐａｓｓｗｏｒｄ")
    assert is_sensitive_label("pass\u200bword")
    assert is_sensitive_label("recovery code")
    assert is_sensitive_label("seed phrase")
    assert not is_sensitive_label("search box")


def test_consequential_word_past_100k():
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label("x " * 60000 + "delete")


def test_parse_verdict_contradictory_extra_fields():
    from friday.human.vision_loop import parse_vision_verdict
    assert parse_vision_verdict(
        {"match": True, "error": "boom", "success": False}) == {}
    assert parse_vision_verdict(
        '{"match": true, "truncated": true}') == {}
    assert parse_vision_verdict({"match": True}) == {"match": True}


def test_judge_ocr_negated_completion():
    from friday.human.vision_loop import Expectation, VisionClosedLoop
    v = VisionClosedLoop()
    assert v._judge_ocr(Expectation("click", label="Send"), "after",
                        ["Send not completed"], []) is None
    assert v._judge_ocr(Expectation("click", label="Send"), "after",
                        ["Send completed"], []) is not None


def test_run_ocr_empty_dict_malformed():
    from friday.human.vision_loop import VisionClosedLoop
    v = VisionClosedLoop()
    v._ocr = lambda path, region: {}
    rows, calls, ok = v._run_ocr(type("F", (), {"path": "x"})(),
                                 (0, 0, 10, 10))
    assert rows == [] and ok is False


def test_frame_capture_mutated_path_not_deleted(tmp_path):
    from friday.human.vision_loop import FrameCapture
    owned = tmp_path / "owned.png"
    other = tmp_path / "other.png"
    owned.write_bytes(b"x")
    other.write_bytes(b"y")
    frame = FrameCapture(path=str(owned), _owned=True)
    frame.path = str(other)
    assert frame.cleanup() is False
    assert other.exists() and owned.exists()


def test_redact_regions_hidpi_edge(tmp_path):
    from PIL import Image
    from friday.human.vision_loop import redact_regions
    path = tmp_path / "frame.png"
    # region 100x100, image 150x150 (1.5x): box x=10..11 maps
    # to pixels 15..16 (ceil) -- pixel 16 must be black.
    Image.new("RGB", (150, 150), (255, 255, 255)).save(path)
    assert redact_regions(str(path), (0, 0, 100, 100),
                          [(10, 10, 1, 1)]) is True
    with Image.open(path) as img:
        assert img.getpixel((16, 16)) == (0, 0, 0)


def test_explicit_failure_contradictions():
    from friday.actions.primitives import _explicit_failure
    assert _explicit_failure({"ok": True, "captcha": True})
    assert _explicit_failure({"ok": True, "complete": False})
    assert _explicit_failure(0)
    assert _explicit_failure([])
    # pinned landed-unknown success shapes are not failures
    assert _explicit_failure({"ok": True, "verified": False}) is None
    assert _explicit_failure({"ok": True, "partial": True}) is None
    assert _explicit_failure(None) is None
    assert _explicit_failure("") is None

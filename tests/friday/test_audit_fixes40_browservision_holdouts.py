"""Audit fixes40 browservision holdouts: residual browser/vision defects.

Fakes/static only: no network, browser, mic, Windows, or API calls.
"""
import asyncio
import types


def _controller(page=None):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._submit = lambda coro: asyncio.run(coro)
    return c


class _Loc:
    """Playwright locator fake: .first narrows count to <=1."""

    def __init__(self, count, log=None):
        self._count = count
        self.log = log if log is not None else []

    @property
    def first(self):
        return _Loc(min(self._count, 1), self.log)

    async def count(self):
        return self._count

    async def click(self, timeout=None):
        self.log.append("click")

    async def scroll_into_view_if_needed(self, timeout=None):
        pass

    async def set_input_files(self, files, timeout=None):
        self.log.append(("upload", tuple(files)))


# ------------------------------------------------ ambiguous identity
def test_locate_count_not_defeated_by_first():
    log = []
    page = types.SimpleNamespace(
        locator=lambda sel: _Loc(2, log),
        get_by_text=lambda *a, **k: _Loc(2, log),
        get_by_role=lambda *a, **k: _Loc(2, log))
    c = _controller(page)
    loc, err = asyncio.run(c._locate(
        {"text": "Send", "tag": "button", "selector": "#send"}))
    assert loc is None and err and "ambiguous" in err


def test_click_text_ambiguous_refused_not_first():
    log = []

    class Page:
        url = "https://example.com/"

        def get_by_text(self, *a, **k):
            return _Loc(2, log)

    c = _controller(Page())
    result = c.click("Send")
    assert result["ok"] is False and log == []
    assert "ambiguous" in result["error"]


def test_upload_ambiguous_input_refused_not_first(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")
    log = []
    page = types.SimpleNamespace(locator=lambda sel: _Loc(2, log))
    c = _controller(page)
    result = c.upload_file([str(target)])
    assert result["ok"] is False and log == []
    assert "ambiguous" in result["error"]


def test_attach_cdp_contradictory_verdict_refused():
    class Page:
        url = "https://example.com/"

    async def _adopt(ctx):
        return Page()

    c = _controller()
    c._verify_fn = lambda ep: {"is_real_chrome": True, "ok": True,
                               "never_chromium": False,
                               "error": "chromium build"}
    async def _connect(ep):
        raise AssertionError("must not attach")
    c._playwright = types.SimpleNamespace(chromium=types.SimpleNamespace(
        connect_over_cdp=_connect))
    try:
        asyncio.run(c._attach_cdp("http://127.0.0.1:9222",
                                  "cdp_real_profile", "x"))
        raised = ""
    except Exception as exc:
        raised = str(exc)
    assert "verification refused" in raised


# ------------------------------------------------ fabricated / landed


def test_result_notes_error_status_and_truncation_variants():
    from friday.browser_unknown import landed_unknown, result_notes
    for result in ({"ok": True, "error": "boom"},
                   {"ok": True, "status": "failed"},
                   {"ok": True, "success": False},
                   {"ok": True, "foreground_verified": False},
                   {"ok": True, "text_truncated": True},
                   {"ok": True, "truncated_label": True},
                   {"ok": True, "landed_unknown": True},
                   {"ok": True, "settle_timed_out": True}):
        assert result_notes(result), result
        assert landed_unknown(result) is True, result
    assert result_notes({"ok": True, "error": "",
                         "status": "ok"}) == []


def test_bounded_note_generic_scheme_userinfo_query():
    from friday.browser_unknown import _bounded_note
    for raw in ("ftp://user:SECRET1@host.example/x?token=SECRET2",
                "ws://host.example/x?token=SECRET3",
                "//user:SECRET4@host.example/x#SECRET5"):
        out = _bounded_note(raw)
        assert "SECRET" not in out, out


def test_empty_unknown_partial_nonempty():
    from friday.browser_unknown import empty_unknown
    obj = types.SimpleNamespace(_read_unknown=True,
                                last_error="partial read",
                                links_supported=False)
    assert empty_unknown(obj, "some text", "text")
    assert empty_unknown(obj, [{"text": "a"}], "links")


def test_measured_viewport_partial_or_error_not_measured():
    from friday.browser_unknown import measured_viewport
    for vp in ({"width": 800, "height": 600, "ok": True,
                "partial": True},
               {"width": 800, "height": 600, "ok": True,
                "error": "dpr unknown"},
               {"width": 800, "height": 600, "success": False}):
        assert measured_viewport(vp)[2], vp


def test_record_result_ok_error_and_false_not_clean():
    c = _controller()
    c._error = "stale"
    c._record_result({"ok": True, "error": "boom"}, "stale")
    assert c._error and "boom" in c._error
    c._error = "stale"
    c._record_result(False, "stale")
    assert c._error


# ------------------------------------------------ dom_settle
def test_settle_unknown_kind_not_dom_fallback():
    from friday.dom_settle import settle_page

    class Page:
        url = "https://example.com/"

        async def evaluate(self, script):
            return [1, 2]

        async def wait_for_timeout(self, ms):
            pass

    out = asyncio.run(settle_page(Page(), 0.2, kind="bogus"))
    assert out.settled is False and out.error


def test_settle_normalise_truncation_not_collision():
    from friday.dom_settle import _normalise
    pairs = [(list(range(100)), list(range(99)) + [9999]),
             ({"k" * 200 + "a": 1}, {"k" * 200 + "b": 1}),
             ([[[[[1]]]]], [[[[[2]]]]])]
    for a, b in pairs:
        try:
            same = _normalise(a) == _normalise(b)
        except Exception:
            same = False
        assert not same, (a, b)


def test_settle_fields_contradiction_not_settled():
    from friday.dom_settle import SettleOutcome
    fields = SettleOutcome(settled=True, timed_out=True,
                           error="timeout").fields()
    assert fields["settled"] is False
    assert fields["settle_error"]


# ------------------------------------------------ controller reads
def test_read_text_total_corrupt_at_cap_is_partial():
    class Page:
        async def evaluate(self, script, cap):
            return {"text": "x" * cap, "total": "99999"}

    c = _controller(Page())
    assert len(c.read_text(10)) == 10
    assert c._error and "truncated" in c._error


def test_get_links_truncated_text_is_partial():
    class Page:
        async def eval_on_selector_all(self, sel, script):
            return {"links": [{"text": "x" * 100,
                               "href": "https://e.example/",
                               "text_truncated": True}],
                    "total": 1}

    c = _controller(Page())
    links = c.get_links()
    assert links and "text_truncated" not in links[0]
    assert c._error and "truncated" in c._error


def test_observe_selector_truncation_and_label_flag():
    script_seen = []

    class Page:
        url = "https://example.com/"

        async def title(self):
            return "t"

        async def evaluate(self, script):
            script_seen.append(script)
            return [{"index": 0, "text": "x" * 80, "role": "button",
                     "tag": "button", "selector": "#" + "a" * 400,
                     "editable": False, "in_view": True,
                     "disabled": False, "visible": True,
                     "truncated_label": True, "x": 1, "y": 2}]

    c = _controller(Page())
    result = c.observe_interactive()
    el = result["elements"][0]
    assert el["truncated_label"] is True
    assert el["selector"] == ""
    assert result.get("partial") is True
    # JS must not fabricate visible/in_view: opacity, aria-hidden
    # and horizontal viewport position are part of the check.
    js = script_seen[0]
    assert "opacity" in js and "aria-hidden" in js
    assert "innerWidth" in js and "truncated_label" in js


def test_click_xy_negative_refused(monkeypatch):
    import sys
    log = []

    class Mouse:
        async def click(self, x, y):
            log.append((x, y))

    page = types.SimpleNamespace(url="https://example.com/",
                                 mouse=Mouse())
    c = _controller(page)
    result = c.click_xy(-5, 10)
    assert result["ok"] is False and log == []
    assert "coordinates" in result["error"]
    fake = types.SimpleNamespace(
        click=lambda x, y: log.append((x, y)))
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    result = d.click_xy(-5, 10)
    assert result["ok"] is False and log == []
    assert "coordinates" in result["error"]


def test_list_tabs_truncation_noted():
    class Tab:
        url = "https://example.com/" + "x" * 5000

        async def title(self):
            return "t" * 2000

    c = _controller(Tab())
    c._context = types.SimpleNamespace(pages=[Tab()])
    tabs = c.list_tabs()
    assert tabs[0].get("url_error") and tabs[0].get("title_error")


def test_switch_tab_corrupt_bring_to_front_not_success():
    class Tab:
        url = "https://example.com/" + "x" * 5000

        async def bring_to_front(self):
            return "false"

        def on(self, *a):
            pass

    tab = Tab()
    c = _controller(tab)
    c._context = types.SimpleNamespace(pages=[tab])
    result = c.switch_tab(0)
    assert result["ok"] is False
    assert result["brought_to_front"] is False


def test_search_truncation_is_partial():
    class Page:
        url = "https://duckduckgo.com/html/?q=query"

        async def goto(self, *a, **k):
            pass

        async def wait_for_timeout(self, ms):
            pass

        async def evaluate(self, script):
            if "innerText" in script:
                return "x" * 5000
            return [self.url, "complete", "t", 5000, 10, 0, 0]

        async def eval_on_selector_all(self, sel, script):
            return [{"text": f"result {i} text",
                     "href": "https://e.example/"}
                    for i in range(30)]

    c = _controller(Page())
    result = c.search_web("query")
    assert result["ok"] is True and result["partial"] is True
    assert len(result["links"]) == 15


def test_landed_echo_sensitive_markers():
    from friday.actions.browser_controller import _landed_echo
    for el in ({"text": "Verification code"},
               {"text": "Card number"},
               {"text": "Enter", "type": "password"},
               {"text": "Auth code"}):
        assert _landed_echo("483920", el) == "[redacted]", el


def test_screenshot_format_and_zero_dims_refused():
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buf, format="JPEG")

    class Page:
        async def screenshot(self, type=None):
            return buf.getvalue()

    c = _controller(Page())
    assert c.screenshot_image() is None
    assert c._error


def test_download_suggested_name_ads_reserved(tmp_path):
    import contextlib

    class Download:
        suggested_filename = "CON.txt:evil"

        async def save_as(self, path):
            self.saved = path
            with open(path, "wb") as fh:
                fh.write(b"x")

    dl = Download()

    class Page:
        url = "https://example.com/"

        def locator(self, sel):
            return _Loc(1)

        @contextlib.asynccontextmanager
        async def expect_download(self, timeout=None):
            yield types.SimpleNamespace(value=self._value())

        async def _value(self):
            return dl

    c = _controller(Page())
    result = c.download_file(
        0, [{"index": 0, "text": "dl", "selector": "#dl",
             "x": 1, "y": 2}], dest_dir=str(tmp_path))
    assert result["ok"] is True
    assert ":" not in result["filename"]
    assert result["filename"].split(".")[0].upper() != "CON"


# ------------------------------------------------ desktop
def test_desktop_observe_visible_inview_truncated():
    from friday.actions.desktop_browser import DesktopBrowserController
    bbox = types.SimpleNamespace(center=(-32000, -32000),
                                 width=0, height=0)
    el = types.SimpleNamespace(
        bbox=bbox, control_type="button", text="x" * 100,
        automation_id="a" * 400, confidence=0.9, enabled=True)
    ocr = types.SimpleNamespace(
        text="y" * 100, bbox=types.SimpleNamespace(
            center=(-10, 50), width=10, height=10), confidence=0.9)
    ws = types.SimpleNamespace(ui_elements=[el], ocr_regions=[ocr],
                               active_window=None)
    d = DesktopBrowserController()
    d._observe_world = lambda: ws
    result = d.observe_interactive()
    ui, ocr_el = result["elements"]
    assert ui["visible"] is False and ui["in_view"] is False
    assert ui["truncated_label"] is True and ui["selector"] == ""
    assert ocr_el["visible"] is False and ocr_el["in_view"] is False
    assert ocr_el["truncated_label"] is True


def test_desktop_unicode_not_typewritten_mangled(monkeypatch):
    import sys
    from friday.actions.desktop_browser import DesktopBrowserController
    calls = []
    fake = types.SimpleNamespace(
        typewrite=lambda t, interval=0: calls.append(t),
        hotkey=lambda *a: None, press=lambda *a: None,
        getActiveWindow=lambda: types.SimpleNamespace(
            activate=lambda: None, isActive=True))
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    d = DesktopBrowserController()
    d._started = True
    d._window = fake.getActiveWindow()
    result = d.type_text("héllo")
    assert result["ok"] is False and calls == []


# ------------------------------------------------ perception browser
def _perception(summary):
    from friday.perception.browser import BrowserPerception
    cache = types.SimpleNamespace(
        get_browser_summary=lambda: summary)
    return BrowserPerception(state_cache=cache)


def test_perception_explicit_not_clickable_and_href_secret():
    p = _perception({
        "elements": [{"tag": "button", "text": "Go",
                      "clickable": False}],
        "links": [{"text": "L",
                   "href": "https://user:SECRET@e.example/"
                           "x?token=SECRET2"}]})
    els = p.get_visible_elements()
    by_text = {e.text: e for e in els}
    assert by_text["Go"].clickable is False
    assert "SECRET" not in repr(by_text["L"].attributes)


def test_perception_section_fallback_and_summary_error():
    p = _perception({"elements": [],
                     "dom_elements": [{"tag": "button",
                                       "text": "Go"}]})
    assert [e.text for e in p.get_visible_elements()] == ["Go"]
    p = _perception({"ok": False, "error": "summary failed",
                     "text": "hello"})
    assert p.get_page_text() == "hello"
    assert p.last_error and "summary" in p.last_error


def test_perception_hints_duplicate_and_secret_key():
    p = _perception({"hints": {"k" * 200 + "a": True,
                               "k" * 200 + "b": False,
                               "password=SECRET": "false"}})
    hints = p.get_hints()
    assert hints.get("k" * 128) is not False
    assert "SECRET" not in (p.last_error or "")


def test_perception_safe_attrs_case_and_markers():
    from friday.perception.browser import _safe_attrs
    out = _safe_attrs({"Value": "SECRET1", "api-key": "SECRET2",
                       "session": "SECRET3", "passwd": "SECRET4",
                       "title": "ok"})
    assert "SECRET" not in repr(out)
    assert out.get("title") == "ok"


# ------------------------------------------------ perception vision
def test_vision_coords_ambiguous_forms_refused():
    from friday.perception.vision import VisionPerception
    v = VisionPerception()
    for text in ("box=0.5 y=0.5", "x=0.5.5 y=0.5",
                 "x=0,5 y=0.5", "max=0.5 y=0.5"):
        assert v._parse_coords(text) is None, text
    assert v._parse_coords("x=0.5 y=0.25") == (0.5, 0.25)


def test_vision_parse_duplicate_and_truncated():
    from friday.perception.vision import VisionPerception
    v = VisionPerception()
    dup = v._parse_response(
        "APP: browser | APP: editor | SCREEN: login | DESC: x")
    assert dup.error and dup.confidence == 0.0
    trunc = v._parse_response(
        "APP: browser | SCREEN: login | DESC: " + "x" * 2000)
    assert trunc.error and trunc.confidence == 0.0
    assert trunc.is_login is False


def test_vision_analyze_truncated_response_not_confident():
    from friday.perception.vision import VisionPerception
    from friday.perception.screen import Screenshot
    from PIL import Image

    class Router:
        def get_models_for_capability(self, cap):
            return ["m"]

        async def complete(self, *a, **k):
            return types.SimpleNamespace(
                text="APP: browser | SCREEN: content | DESC: ok",
                truncated=True)

    v = VisionPerception(model_router=Router())
    shot = Screenshot(image=Image.new("RGB", (4, 4)), width=4,
                      height=4, pixel_hash="", timestamp=0)
    analysis = asyncio.run(v.analyze(shot))
    assert analysis.error and analysis.confidence == 0.0


def test_vision_screenshot_extreme_aspect():
    from friday.perception.vision import VisionPerception
    from friday.perception.screen import Screenshot
    from PIL import Image
    v = VisionPerception()
    shot = Screenshot(image=Image.new("RGB", (100000, 1)),
                      width=100000, height=1, pixel_hash="",
                      timestamp=0)
    assert v._screenshot_to_data_url(shot)


# ------------------------------------------------ config / strategy
def test_config_corrupt_value_not_primary_substitution(tmp_path):
    import json
    from friday.config import browser_config as bc
    (tmp_path / "config.json").write_text(json.dumps(
        {"chrome_profile": 123}), encoding="utf-8")
    choice = bc.resolve_browser_choice(
        environ={"HOME": str(tmp_path)}, config_dir=tmp_path,
        home=tmp_path)
    assert choice.configured_missing is True
    assert choice.source == "none"


def test_choice_strategy_overlong_identity_dropped():
    from friday.config.browser_config import ResolvedBrowserChoice
    from friday.actions.browser_strategy import (
        BrowserMode, BrowserStrategy)
    choice = ResolvedBrowserChoice(
        user_data_dir="/" + "x" * 3000,
        profile_directory="P" * 300, display_name="x",
        source="primary")
    assert choice.user_data_dir is None
    assert choice.profile_directory is None
    s = BrowserStrategy(mode=BrowserMode.CDP_LAUNCH, reason="r",
                        needs_user_session=False,
                        user_data_dir="/" + "x" * 3000,
                        profile_directory="P" * 300)
    assert s.user_data_dir is None and s.profile_directory is None


def test_choice_to_dict_mutated_chromium_and_email():
    from friday.config.browser_config import ResolvedBrowserChoice
    choice = ResolvedBrowserChoice(
        user_data_dir="/tmp/Chrome/User Data",
        profile_directory="Profile 1", display_name="x",
        source="primary", email_masked="owner@example.com")
    choice.user_data_dir = "/tmp/Chromium/User Data"
    out = choice.to_dict()
    assert out["never_chromium"] is False
    assert out["user_data_dir"] is None
    assert "owner@example.com" not in repr(out)


def test_strategy_corrupt_choice_never_raises(monkeypatch):
    import friday.config.browser_config as bc
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)
    monkeypatch.setattr(bc, "resolve_browser_choice",
                        lambda **kw: object())
    s = resolve_browser_strategy(
        "open example", cdp_enabled_fn=lambda: False)
    assert s.mode is BrowserMode.DESKTOP_CONTROL


# ------------------------------------------------ vision_loop
def test_vision_norm_truncation_not_identity_or_safe():
    from friday.human.vision_loop import (
        _label_relation, is_consequential_label, kind_of)
    long_a = "word " * 300 + "alpha"
    long_b = "word " * 300 + "beta"
    assert _label_relation(long_a, long_b) is False
    assert is_consequential_label("x " * 600 + "delete") is True
    assert kind_of("x " * 600 + "episode") == "episode"


def test_sensitive_ocr_row_past_1000_not_missed():
    from friday.human.vision_loop import _sensitive_ocr_regions
    rows = [("x" * 1100 + " password hunter2", (0, 0, 100, 20))]
    boxes, band, unlocatable = _sensitive_ocr_regions(
        rows, crop_w=500, crop_h=500)
    assert boxes or unlocatable


def test_run_ocr_truncated_privacy_incomplete():
    # Pinned shape: capped rows return ok with _ocr_truncated;
    # the privacy consumer must still mask/withhold instead of
    # trusting "no secret boxes" from incomplete detection.
    import io
    from PIL import Image
    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)
    from PIL import ImageDraw
    buf = io.BytesIO()
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([80, 80, 120, 120], fill=(0, 0, 255))
    draw.rectangle([10, 10, 60, 30], fill=(0, 0, 0))
    img.save(buf, format="PNG")
    png = buf.getvalue()
    loop = VisionClosedLoop(
        capture=lambda region: png,
        ocr=lambda path, region: [("row", (0, 0, 10, 10))] * 1001,
        vision=lambda prompt, path: (
            '{"match": true, "observed_label": "Send",'
            ' "observed_kind": "button", "confidence": 0.9}'))
    expect = Expectation(
        action="click", label="Send", kind="button",
        window_rect=(0, 0, 200, 200),
        target_bounds=(80, 80, 40, 40), neighbours_safe=True,
        after_proof=True)
    cands = [Candidate(label="Send", kind="button", source="dom",
                       bounds=(80, 80, 40, 40)),
             Candidate(label="Send", kind="button", source="dom",
                       bounds=(10, 10, 40, 40))]
    decision = loop.verify_before(
        expect, cands, foreground=True, occluded=False,
        modal_present=False)
    assert decision.neighbours_masked is True or \
        decision.withheld is True


def test_redact_regions_scaled_image(tmp_path):
    from PIL import Image
    from friday.human.vision_loop import redact_regions
    path = tmp_path / "frame.png"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(path)
    # Region is 100x100 logical, image is 2x: box (50,50,50,50)
    # must black the bottom-right quadrant of the image.
    assert redact_regions(str(path), (0, 0, 100, 100),
                          [(50, 50, 50, 50)]) is True
    img = Image.open(path).convert("RGB")
    assert img.getpixel((150, 150)) == (0, 0, 0)
    assert img.getpixel((25, 25)) == (255, 255, 255)


def test_black_out_box_outside_crop_refused(tmp_path):
    from PIL import Image
    from friday.human.vision_loop import mask_neighbour_regions
    path = tmp_path / "frame.png"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(path)
    # A declared sensitive box wholly outside the crop cannot be
    # blacked: masking must fail closed, not silently pass.
    assert mask_neighbour_regions(
        str(path), (0, 0, 100, 100), (40, 40, 20, 20),
        sensitive_boxes=[(500, 500, 50, 50)]) is False


def test_assess_highlighted_corrupt_not_highlighted():
    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)
    cand = Candidate(label="Send", kind="button", highlighted=True)
    object.__setattr__(cand, "highlighted", "false")
    loop = VisionClosedLoop()
    state, reasons = loop.assess(
        Expectation(action="click", label="Send", kind="button",
                    needs_highlight=True),
        [cand], foreground=True, occluded=False,
        modal_present=False)
    assert state != "conclusive" and reasons


def test_frame_capture_overlong_path_not_truncated_identity():
    from friday.human.vision_loop import FrameCapture
    frame = FrameCapture(path="/" + "x" * 5000, _owned=True)
    assert frame.path == ""


def test_decision_reason_codes_hard_past_cap_kept():
    from friday.human.vision_loop import Decision, ReasonCode
    codes = [ReasonCode.SCAN_TRUNCATED] * 60 + [
        ReasonCode.DUPLICATE_CANDIDATES]
    d = Decision("refuse", reason_codes=tuple(codes))
    assert ReasonCode.DUPLICATE_CANDIDATES in d.reason_codes


def test_cache_key_label_truncated_distinct():
    from friday.human.vision_loop import (
        Expectation, FrameCapture, VisionClosedLoop)
    loop = VisionClosedLoop()
    frame = FrameCapture(path="/tmp/x.png", digest="abc",
                         region=(0, 0, 100, 100))
    a = Expectation(action="click", label="x" * 1000)
    b = Expectation(action="click", label="x" * 1001)
    assert loop._cache_key(a, "before", frame) != \
        loop._cache_key(b, "before", frame)

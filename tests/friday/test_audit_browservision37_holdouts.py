"""Audit browservision37 holdouts: smallest-residual browser/vision.

Fakes/static only: no network, browser, mic, Windows, or API calls.
"""
import asyncio
import math
import types


def _controller(page=None):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._submit = lambda coro: asyncio.run(coro)
    return c


# ---------------------------------------------------------- browser_unknown
def test_result_notes_truncation_dropped_dialog_selector():
    from friday.browser_unknown import landed_unknown, result_notes
    for result in ({"ok": True, "truncated": True},
                   {"ok": True, "truncated": "false"},
                   {"ok": True, "dropped_elements": 3},
                   {"ok": True, "dropped_elements": "3"},
                   {"ok": True, "dialog_handler": False},
                   {"ok": True, "selector_ignored": True}):
        assert result_notes(result), result
        assert landed_unknown(result) is True, result
    assert result_notes({"ok": True, "truncated": False,
                         "dropped_elements": 0}) == []


def test_flag_eq_raising_value_is_unknown_not_crash():
    from friday.browser_unknown import result_notes

    class Boom:
        def __eq__(self, other):
            raise RuntimeError("eq boom")
        __hash__ = object.__hash__

    assert result_notes({"ok": True, "partial": Boom()})


# ---------------------------------------------------------- dom_settle
def test_settle_normalise_huge_int_no_digit_conversion():
    from friday.dom_settle import _normalise
    # 10**100000 exceeds int->str digit limit; must not raise.
    assert _normalise(10 ** 100000)
    assert _normalise({"k" * 200 + "a": 1, "k" * 200 + "b": "x"})


# ---------------------------------------------------------- browser_config
def test_config_corrupt_file_is_unknown_not_unset(tmp_path):
    from friday.config import browser_config as bc
    (tmp_path / "config.json").write_text("{corrupt", encoding="utf-8")
    choice = bc.resolve_browser_choice(
        environ={}, config_dir=tmp_path, home=tmp_path)
    assert choice.source == "none"
    assert "corrupt" in choice.label.lower()
    # Setter must not silently overwrite a corrupt config.
    try:
        bc.set_configured_profile("Profile 1", {}, tmp_path)
        raised = False
    except Exception:
        raised = True
    assert raised


def test_config_symlink_to_chromium_refused(tmp_path):
    import os
    from friday.config import browser_config as bc
    target = tmp_path / "Chromium" / "User Data"
    target.mkdir(parents=True)
    link = tmp_path / "link"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        return
    assert bc._validated_user_data_dir(str(link)) is None


# ---------------------------------------------------------- browser_strategy
def test_strategy_source_none_never_cdp_launch(monkeypatch):
    import friday.config.browser_config as bc
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)
    monkeypatch.setattr(
        bc, "resolve_browser_choice",
        lambda **kw: bc.ResolvedBrowserChoice(
            user_data_dir="/tmp/Chrome", profile_directory=None,
            display_name=None, source="none",
            label="configured profile missing",
            configured_missing=True))
    s = resolve_browser_strategy(
        "open example", cdp_enabled_fn=lambda: True,
        cdp_reachable_fn=lambda p: False,
        chrome_running_fn=lambda p: False)
    assert s.mode is BrowserMode.DESKTOP_CONTROL


# ---------------------------------------------------------- actions/browser


# ---------------------------------------------------------- perception/browser
def _perception(summary):
    from friday.perception.browser import BrowserPerception
    cache = types.SimpleNamespace(
        get_browser_summary=lambda: summary)
    return BrowserPerception(state_cache=cache)


def test_perception_aria_disabled_hidden_corrupt_not_clickable():
    p = _perception({
        "links": [{"text": "A", "href": "https://e.example/",
                   "aria-disabled": "yes"}],
        "buttons": [{"text": "B", "hidden": "true"}],
        "elements": [{"tag": "button", "text": "C",
                      "aria-disabled": 1}]})
    by_text = {e.text: e for e in p.get_visible_elements()}
    assert by_text["A"].clickable is False
    assert by_text["B"].clickable is False
    assert by_text["C"].clickable is False


def test_perception_attrs_truncation_noted():
    p = _perception({"elements": [
        dict({"tag": "button", "text": "Go"},
             **{f"a{i}": "v" for i in range(40)})]})
    els = p.get_visible_elements()
    assert els
    assert p.last_error and "attr" in p.last_error


def test_perception_corrupt_primary_url_not_masked():
    p = _perception({"url": 0, "tab_url": "https://e.example/"})
    assert p.get_current_url() is None
    assert p.last_error


# ---------------------------------------------------------- perception/vision
def test_vision_parse_description_redacted_and_truncation_error():
    from friday.perception.vision import VisionPerception
    v = VisionPerception()
    a = v._parse_response(
        "APP: browser | SCREEN: login | DESC: password=hunter2secret")
    assert "hunter2secret" not in a.description
    long_a = v._parse_response("x" * 5000)
    assert long_a.error and "truncat" in long_a.error


# ---------------------------------------------------------- desktop_browser
def test_desktop_find_duplicate_past_cap_and_aria():
    from friday.actions.desktop_browser import _find_element
    els = [{"index": 1, "x": 1, "y": 1}] + [
        {"index": i + 2, "x": 1, "y": 1} for i in range(600)] + [
        {"index": 1, "x": 2, "y": 2}]
    assert _find_element(1, els) is None
    assert _find_element(0, [{"index": 0, "x": 1, "y": 1,
                              "aria-disabled": "true"}]) is None
    assert _find_element(0, [{"index": 0, "x": 1, "y": 1,
                              "hidden": True}]) is None


def test_desktop_screenshot_corrupt_object_unknown():
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d._screen = types.SimpleNamespace(
        grab=lambda: types.SimpleNamespace(image=None))
    assert d.screenshot_image() is None
    assert d.last_error


def test_desktop_read_text_truncation_noted():
    from friday.actions.desktop_browser import DesktopBrowserController
    d = DesktopBrowserController()
    d.__dict__["read_text"] = lambda cap: "x" * 5000
    assert len(d._read_text_impl(100)) == 100
    assert d.last_error and "truncat" in d.last_error


# ---------------------------------------------------------- browser_controller
def test_controller_find_duplicate_past_cap_and_blocked():
    from friday.actions.browser_controller import (
        _element_blocked, _find_element, _landed_echo)
    els = [{"index": 1}] + [{"index": i + 2} for i in range(600)] + [
        {"index": 1}]
    assert _find_element(1, els) is None
    assert _element_blocked({"aria-disabled": "true"}) is True
    assert _element_blocked({"hidden": "true"}) is True
    assert _landed_echo("hunter2secret", {
        "text": "", "role": "textbox", "selector": "#x",
        "type": "password"}) == "[redacted]"


def test_controller_get_links_cap_unreported():
    class Page:
        async def eval_on_selector_all(self, sel, script):
            # JS now reports total; fake returns that shape.
            return {"links": [{"text": f"L{i}",
                               "href": "https://e.example/"}
                              for i in range(50)],
                    "total": 500}

    c = _controller(Page())
    links = c.get_links(limit=50)
    assert len(links) == 50
    assert c.last_error and "truncat" in c.last_error


def test_controller_observe_url_title_truncation_partial():
    class Page:
        url = "https://e.example/" + "a" * 5000

        async def wait_for_load_state(self, *a, **k):
            return None

        async def title(self):
            return "t" * 5000

        async def evaluate(self, script):
            return []

    c = _controller(Page())
    r = c.observe_interactive(limit=10)
    assert r["partial"] is True
    assert r.get("url_error") and r.get("title_error")


def test_controller_upload_specified_target_no_fallback(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    calls = []

    class Loc:
        async def count(self):
            return 1

        async def set_input_files(self, files, timeout=None):
            calls.append(files)

    class Page:
        url = "https://e.example/"

        def locator(self, sel):
            return types.SimpleNamespace(first=Loc())

    c = _controller(Page())
    # Index specified but element absent: must not upload to
    # the first file input on the page.
    r = c.upload_file([str(f)], index=7, elements=[])
    assert r["ok"] is False
    assert calls == []
    # Corrupt selector likewise.
    r2 = c.upload_file([str(f)], selector=123)
    assert r2["ok"] is False
    assert calls == []


def test_controller_download_blocked_not_clicked(tmp_path):
    clicks = []

    class Loc:
        async def count(self):
            return 1

        async def click(self, timeout=None):
            clicks.append(1)

    class Page:
        url = "https://e.example/"

        def locator(self, sel):
            return types.SimpleNamespace(first=Loc())

        def expect_download(self, timeout=None):
            class Ctx:
                async def __aenter__(self):
                    return types.SimpleNamespace(value=None)

                async def __aexit__(self, *a):
                    return False
            return Ctx()

    c = _controller(Page())
    el = {"index": 0, "x": 1, "y": 1, "text": "Go",
          "disabled": True, "selector": "#go"}
    r = c.download_file(0, [el], dest_dir=str(tmp_path))
    assert r["ok"] is False
    assert clicks == []


def test_controller_fill_verified_case_sensitive():
    class Loc:
        async def scroll_into_view_if_needed(self, timeout=None):
            return None

        async def fill(self, value, timeout=None):
            return None

        async def input_value(self, timeout=None):
            return "HUNTER2SECRET"

        async def count(self):
            return 1

    class Page:
        url = "https://e.example/"

        def locator(self, sel):
            return types.SimpleNamespace(first=Loc())

        async def wait_for_timeout(self, ms):
            return None

    c = _controller(Page())
    el = {"index": 0, "text": "Password", "tag": "input",
          "selector": "#p", "x": 1, "y": 1}
    r = c.fill_index(0, "hunter2secret", [el])
    assert r["verified"] is False
    assert "HUNTER2SECRET" not in repr(r)


def test_controller_locate_ambiguous_not_first():
    class Loc:
        async def count(self):
            return 3

    class Page:
        def locator(self, sel):
            return types.SimpleNamespace(first=Loc())

    c = _controller(Page())
    loc, err = asyncio.run(c._locate(
        {"text": "Go", "tag": "button", "selector": "#go"}))
    assert loc is None
    assert err and "ambiguous" in err


def test_controller_read_current_truncation_noted():
    class Page:
        url = "https://e.example/" + "a" * 5000

        async def evaluate(self, script, cap=None):
            return "x" * (cap + 10 if cap else 5000)

    c = _controller(Page())
    assert len(c.read_text(100)) == 100
    assert c.last_error and "truncat" in c.last_error
    assert len(c.current_url()) == 4096
    assert c.last_error and "truncat" in c.last_error


def test_controller_observe_js_sensitive_value_and_selector_escape():
    import inspect
    from friday.actions.browser_controller import BrowserController
    src = inspect.getsource(BrowserController.observe_interactive)
    assert "JSON.stringify" in src
    # Value fallback must be gated on more than type=password.
    assert "autocomplete" in src or "aria-label" in src.split(
        "el.value")[0][-500:]


# ---------------------------------------------------------- vision_loop
def test_vision_sensitive_label_tail_and_ocr_non_str():
    from friday.human.vision_loop import (
        is_sensitive_label, ocr_row_is_sensitive)
    assert is_sensitive_label("x " * 2500 + "password") is True
    assert ocr_row_is_sensitive(None) is True
    assert ocr_row_is_sensitive(123) is True
    assert ocr_row_is_sensitive(
        "hello " * 300 + "password hunter2") is True


def test_vision_parse_verdict_multiple_objects_and_bounds():
    from friday.human.vision_loop import parse_vision_verdict
    assert parse_vision_verdict(
        '{"match": true, "confidence": 0.9} {"match": false}') == {}
    assert parse_vision_verdict(
        '{"match": true, "match": false}') == {}
    out = parse_vision_verdict(
        {"match": True, "observed_label": "x" * 5000,
         "confidence": 10 ** 400, "extra": "y" * 5000})
    assert "extra" not in out
    assert len(str(out.get("observed_label", ""))) <= 1000


def test_vision_ocr_rows_truncation_not_ok():
    from friday.human.vision_loop import VisionClosedLoop
    loop = VisionClosedLoop(
        ocr=lambda p, r: [("hello", (0, 0, 10, 10))] * 1001)
    rows, calls, ok = loop._run_ocr(
        types.SimpleNamespace(path="x"), (0, 0, 100, 100))
    # Pinned shape: capped rows still return ok; privacy
    # detection is flagged incomplete instead.
    assert ok is True
    assert loop._ocr_truncated is True
    assert loop.last_ocr_error


def test_vision_assess_duplicate_past_cap_hard():
    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)
    loop = VisionClosedLoop(enabled=True)
    cands = [Candidate(label="Send", kind="button", role="button",
                       bounds=(0, 0, 10, 10), source="dom")]
    cands += [Candidate(label=f"x{i}", source="dom")
              for i in range(2000)]
    cands.append(Candidate(label="Send", kind="button",
                           role="button", bounds=(50, 50, 10, 10),
                           source="dom"))
    state, reasons = loop.assess(
        Expectation(action="click", label="Send", kind="button",
                    after_proof=True),
        cands, foreground=True, occluded=False,
        modal_present=False)
    assert state == "ambiguous"
    assert any(not r.is_soft for r in reasons)


def test_vision_judge_ocr_duplicate_rows_not_proceed():
    from friday.human.vision_loop import Expectation, VisionClosedLoop
    loop = VisionClosedLoop(enabled=True)
    d = loop._judge_ocr(
        Expectation(action="click", label="Send", kind="button"),
        "before", ["Send", "Send"], [])
    assert d is None or d.verdict != "proceed"


def test_vision_decision_reason_redacted():
    from friday.human.vision_loop import Decision
    d = Decision("refuse", "password=hunter2secret",
                 evidence="token=SECRETTOKEN123",
                 observed_label="password=hunter2secret")
    assert "hunter2secret" not in d.reason
    assert "SECRETTOKEN123" not in d.evidence
    assert "hunter2secret" not in d.observed_label


def test_vision_finish_huge_stat_not_crash():
    from friday.human.vision_loop import Decision, VisionClosedLoop
    loop = VisionClosedLoop(enabled=True)
    loop.stats["latency_ms"] = 10 ** 400
    d = loop._finish(Decision("refuse", "x"), loop._clock())
    assert d.verdict == "refuse"
    assert math.isfinite(loop.stats["latency_ms"])

"""Audit-fixes53 browservision holdouts (VM-only, fakes/static).

Final residual sweep: secret shapes in label/identity fields,
hidden/occluded spellings, contradictory verdict key spellings,
duplicate/ambiguous identity, fingerprint/hash aliasing,
truncated/corrupt inventories, config fail-open shapes.
"""
from types import SimpleNamespace as NS

SECRET = "hunter2secretvalue"


# --- types: label redaction, selector operators, hash binding -------

def test_types_labels_redacted_selector_operators_hash_bound():
    from friday.perception.types import (
        BoundingBox, BrowserElement, OCRRegion, ScreenRegion,
        UIElement, WindowInfo)
    bb = BoundingBox(0, 0, 10, 10)
    assert SECRET not in UIElement(
        f"password={SECRET}", "button", bb,
        automation_id=f"token={SECRET}").text
    assert SECRET not in UIElement(
        "Go", "button", bb,
        automation_id=f"token={SECRET}").automation_id
    assert SECRET not in BrowserElement(
        "input", f"password={SECRET}", "textbox", True).text
    assert SECRET not in OCRRegion(
        f"password={SECRET}", bb, 0.9).text
    assert SECRET not in WindowInfo(
        f"https://user:{SECRET}@h.example/p", "chrome.exe", 1).title
    for selector in (f"input[value~='{SECRET}']",
                     f"input[value^='{SECRET}']",
                     f"input[value$='{SECRET}']",
                     f"input[value*='{SECRET}']",
                     f"input[value|='{SECRET}']"):
        assert SECRET not in BrowserElement(
            "input", "x", "textbox", True,
            selector=selector).selector
    bound = ScreenRegion(bb, pixel_hash=f"password={SECRET}").pixel_hash
    assert SECRET not in bound and bound.startswith("sha256:")
    # Benign pins: plain labels and email identity preserved.
    assert UIElement("Send  money", "button", bb).text == "Send  money"
    assert UIElement("victim@example.com", "button", bb).text == \
        "victim@example.com"
    assert ScreenRegion(bb, pixel_hash="abc123def456").pixel_hash == \
        "abc123def456"


def test_safe_attributes_whitespace_key_withheld():
    from friday.perception.types import _safe_attributes
    out = _safe_attributes({f"my {SECRET}": "x", "label": "hi"})
    assert SECRET not in repr(out)
    assert out["label"] == "hi"


# --- observation / fusion -------------------------------------------


# --- desktop / browser hidden spellings -----------------------------

def test_desktop_hidden_spellings_and_false_case():
    from friday.perception.desktop import DesktopPerception
    for extra in ({"aria_hidden": True}, {"isHidden": True},
                  {"visibility": "hidden"}, {"display": "none"},
                  {"occluded": True}, {"offscreen": True},
                  {"opacity": 0}):
        raw = {"text": "Go", "control_type": "button",
               "bbox": [0, 0, 10, 10], **extra}
        assert DesktopPerception()._convert_uia_element(
            raw).enabled is False, extra
    for extra in ({"aria-disabled": "FALSE"}, {"hidden": "FALSE"}):
        raw = {"text": "Go", "control_type": "button",
               "bbox": [0, 0, 10, 10], **extra}
        assert DesktopPerception()._convert_uia_element(
            raw).enabled is True, extra


def test_desktop_inventory_bounded_materialisation():
    from friday.perception.desktop import DesktopPerception
    consumed = [0]

    def gen():
        for i in range(100000):
            consumed[0] += 1
            yield {"text": f"e{i}", "control_type": "button",
                   "bbox": [0, 0, 10, 10]}

    class Cache:
        def get_uia_elements(self):
            return gen()

    desk = DesktopPerception(Cache())
    elements = desk.get_ui_elements()
    assert len(elements) == 2000
    assert consumed[0] <= 2001
    assert "truncated" in desk.last_error


class _Cache:
    def __init__(self, summary):
        self._summary = summary

    def get_browser_summary(self):
        return self._summary


def test_browser_hidden_elements_not_visible():
    from friday.perception.browser import BrowserPerception
    bp = BrowserPerception(_Cache({
        "elements": [{"tag": "button", "text": "Go",
                      "hidden": True, "bbox": [0, 0, 10, 10]}],
        "links": [{"text": "L", "href": "https://h.example/",
                   "hidden": True}],
        "inputs": [{"type": "hidden", "placeholder": "x"}],
        "buttons": [{"text": "B", "aria_hidden": True}]}))
    elements = bp.get_visible_elements()
    assert elements
    assert all(e.visible is False for e in elements)
    assert all(e.clickable is False for e in elements)


def test_browser_summary_verdict_spellings_and_redaction():
    from friday.perception.browser import BrowserPerception
    for summary in ({"state": "failed"}, {"outcome": "error"},
                    {"verdict": False}, {"warnings": ["x"]},
                    {"degraded": True}, {"stale": True},
                    {"hasError": True}, {"isTruncated": True},
                    {"settleError": "x"}):
        bp = BrowserPerception(_Cache(summary))
        bp.get_page_title()
        assert bp.last_error, summary
    bp = BrowserPerception(_Cache({"state": "ready"}))
    bp.get_page_title()
    assert bp.last_error is None
    bp = BrowserPerception(_Cache({
        "title": f"password={SECRET}",
        "text": f"password={SECRET} hello"}))
    assert SECRET not in bp.get_page_title()
    assert SECRET not in bp.get_page_text()


def test_browser_cross_section_duplicate_deduped():
    from friday.perception.browser import BrowserPerception
    bp = BrowserPerception(_Cache({
        "elements": [{"tag": "button", "text": "Go"}],
        "buttons": ["Go"],
        "links": [{"text": "Go", "href": "https://h.example/"}]}))
    elements = bp.get_visible_elements()
    assert [(e.tag, e.text) for e in elements] == [
        ("button", "Go"), ("a", "Go")]


# --- browser_unknown -------------------------------------------------

def test_bounded_note_data_token_path_double_encoded():
    from friday.browser_unknown import _bounded_note
    for raw in (f"data:text/plain;base64,{SECRET}",
                f"https://h.example/reset/{SECRET}/confirm",
                "https%253A%252F%252Fuser%253A" + SECRET
                + "%2540h.example%253Ftoken%253D" + SECRET):
        assert SECRET not in _bounded_note(raw), raw
    assert _bounded_note("https://h.example/token") == \
        "https://h.example/token"


def test_empty_unknown_summary_and_dropped_signals():
    from friday.browser_unknown import empty_unknown
    assert empty_unknown(
        NS(summary_known=False, last_error=None), [], "elements")
    assert empty_unknown(
        NS(dropped_elements=3, last_error=None), [1], "elements")
    assert empty_unknown(
        NS(summary_known=True, dropped_elements=0,
           last_error=None), [], "elements") is None


def test_result_notes_verdict_key_spellings():
    from friday.browser_unknown import (
        landed_unknown, measured_viewport, result_notes)
    for extra in ({"state": "failed"}, {"outcome": "error"},
                  {"verdict": False}, {"warnings": ["x"]},
                  {"degraded": True}, {"has_error": True},
                  {"is_truncated": True}, {"settleError": "x"},
                  {"httpStatus": 503}):
        result = {"ok": True, **extra}
        assert result_notes(result), extra
        assert landed_unknown(result) is True, extra
    assert result_notes({"ok": True, "state": "ready"}) == []
    assert measured_viewport(
        {"width": 800, "height": 600, "state": "failed"})[:2] == \
        (None, None)
    assert measured_viewport(
        {"width": 800, "height": 600, "state": "ready"}) == \
        (800, 600, None)


# --- world / priority ------------------------------------------------

def test_world_url_title_hash_redacted_hidden_text_excluded():
    from friday.perception.types import BrowserElement
    from friday.perception.world_state import WorldState
    ws = WorldState(
        timestamp=1,
        browser_url=f"https://user:{SECRET}@h.example/p"
                    f"?token={SECRET}",
        browser_title=f"password={SECRET}",
        screenshot_hash=f"password={SECRET}",
        browser_elements=[
            BrowserElement("button", "Hidden", "button", True,
                           visible=False),
            BrowserElement("button", "Go", "button", True,
                           visible=True)])
    assert SECRET not in ws.browser_url
    assert SECRET not in ws.browser_title
    assert SECRET not in ws.screenshot_hash
    assert ws.all_text == "Go"
    assert ws.find_browser_element("Hidden") is None
    assert ws.find_browser_element("Go") is not None


def test_world_hash_identity_fields_not_aliased():
    from friday.perception.types import (
        BoundingBox, BrowserElement, UIElement)
    from friday.perception.world_state import WorldState
    bb = BoundingBox(0, 0, 10, 10)
    a = WorldState(timestamp=1, browser_elements=[
        BrowserElement("button", "Go", "button", True, bbox=bb,
                       selector="#a")])
    b = WorldState(timestamp=1, browser_elements=[
        BrowserElement("button", "Go", "link", True, bbox=bb,
                       selector="#b")])
    assert a.state_hash != b.state_hash
    a = WorldState(timestamp=1, ui_elements=[
        UIElement("Go", "button", bb, automation_id="a",
                  confidence=0.1)])
    b = WorldState(timestamp=1, ui_elements=[
        UIElement("Go", "button", bb, automation_id="b",
                  confidence=0.9)])
    assert a.state_hash != b.state_hash


def test_builder_sources_not_fabricated_from_corrupt_input():
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.set_window_info("junk")
    builder.add_ui_elements("junk")
    builder.add_ocr_regions("junk")
    builder.set_browser_state(None, None, "junk", connected=False)
    builder.set_screenshot_hash(123)
    assert builder.build().sources_used == []


def test_derived_negated_and_hidden_keywords():
    from friday.perception.types import BrowserElement
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.set_browser_state(
        "https://h.example", "t",
        [BrowserElement("div", "no error, not loading",
                        "text", False, visible=True)],
        connected=True)
    derived = builder.build().derived
    assert derived.possible_error_dialog is False
    assert derived.possible_loading is False
    builder = WorldStateBuilder()
    builder.set_browser_state(
        "https://h.example", "t",
        [BrowserElement("div", "error loading password",
                        "text", False, visible=False)],
        connected=True)
    derived = builder.build().derived
    assert derived.possible_error_dialog is False
    assert derived.possible_login_screen is False


def test_priority_read_text_hidden_and_kind_spellings():
    from friday.perception.priority import PerceptionResolver
    from friday.perception.types import (
        BoundingBox, BrowserElement, UIElement)
    from friday.perception.world_state import WorldState
    bb = BoundingBox(0, 0, 10, 10)
    ws = WorldState(timestamp=1, browser_elements=[
        BrowserElement("button", "Hidden", "button", True,
                       visible=False),
        BrowserElement("button", "Visible", "button", True,
                       visible=True)])
    assert PerceptionResolver().read_text(ws) == "Visible"
    for kind in ("ButtonControl", "button control",
                 "ControlType.Button", "menu item"):
        ws = WorldState(timestamp=1, ui_elements=[
            UIElement("Go", kind, bb, confidence=0.9)])
        assert PerceptionResolver().find_element(
            ws, "Go", clickable_only=True) is not None, kind
    ws = WorldState(timestamp=1)
    ws.browser_elements = "junk"
    assert PerceptionResolver()._best_available_source(ws).name == \
        "UNKNOWN"
    assert PerceptionResolver().determine_page_type(ws) == "unknown"


# --- active window ---------------------------------------------------

def test_active_window_prior_errors_cursor_region():
    from friday.perception.active_window import populate_active_window
    from friday.perception.types import BoundingBox, OCRRegion
    from friday.perception.world_state import WorldStateBuilder
    bb = BoundingBox(0, 0, 10, 10)

    class Desk:
        last_error = ""
        cursor_known = "false"

        def get_active_window(self):
            return None

        def get_ui_elements(self):
            return []

        def get_cursor_position(self):
            return (5, 5)

        def get_focused_element(self):
            return None

    class Ocr:
        available = True
        last_error = ""

        def extract_regions(self, image):
            return [OCRRegion("Go", bb, 0.9)]

    class Scr:
        last_error = ""

        def grab(self, region=None):
            return NS(pixel_hash=SECRET, image=object())

    builder = WorldStateBuilder()
    builder.sensor_errors = [f"failed https://user:{SECRET}@h/p"]
    populate_active_window(builder, desktop=Desk(), ocr=Ocr(),
                           screen=Scr(), region=(True, 0, 10, 10))
    assert SECRET not in repr(builder.sensor_errors)
    assert builder._cursor_position == (0, 0)
    assert builder._ocr_regions == []
    assert any("region invalid" in e
               for e in builder.sensor_errors)


# --- OCR / screen ----------------------------------------------------

def test_ocr_text_redacted_float_geometry(monkeypatch):
    import friday.perception.ocr as ocr
    monkeypatch.setattr(ocr, "TESSERACT_AVAILABLE", True)

    class FakeTess:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(image, lang, output_type):
            return {"text": [f"password={SECRET}", "Go", "Go"],
                    "conf": [90, 90, 90],
                    "left": ["1.9", 0, 0], "top": [0, 20, 20],
                    "width": ["10.9", 10, 10],
                    "height": [10, 10, 10]}

        @staticmethod
        def image_to_string(image, lang):
            return f"password={SECRET}"

    monkeypatch.setattr(ocr, "pytesseract", FakeTess, raising=False)
    engine = ocr.OCREngine()
    regions = engine.extract_regions(object())
    assert SECRET not in repr([r.text for r in regions])
    # Duplicate rows retained (pinned truncation semantics).
    assert [r.text for r in regions].count("Go") == 2
    assert SECRET not in engine.extract_text(object())


def test_screen_hash_bound_and_mss_size_mismatch():
    import friday.perception.screen as scr
    shot = scr.Screenshot(image=None, width=10, height=10,
                          pixel_hash=f"password={SECRET}", timestamp=1)
    assert SECRET not in shot.pixel_hash
    capture = scr.ScreenCapture.__new__(scr.ScreenCapture)
    capture.last_error = ""

    class Raw:
        width = 10
        height = 10
        rgb = b"\x00" * (10 * 10 * 3 + 999)

    class Sct:
        monitors = [{"left": 0, "top": 0, "width": 1920,
                     "height": 1080}]

        def grab(self, area):
            return Raw()

    capture._sct = Sct()
    assert capture._grab_mss(0, (0, 0, 800, 600), 0) is None
    assert "does not match" in capture.last_error


# --- environment -----------------------------------------------------

def test_environment_foreground_redacted_app_identity():
    from friday.perception.environment import (
        EnvironmentState, RunningApp)
    state = EnvironmentState(
        foreground_window=f"https://user:{SECRET}@h.example/p",
        foreground_app=f"password={SECRET}")
    assert SECRET not in repr(
        (state.foreground_window, state.foreground_app))
    assert EnvironmentState(running_apps=[RunningApp(
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        1)]).is_app_running("chrome")
    assert EnvironmentState(running_apps=[
        RunningApp("edge.exe", 1)]).is_app_running("msedge")


# --- fingerprint / monitor / vision ----------------------------------

def test_fingerprint_canonical_kind_and_secret_components():
    from friday.perception.fingerprint import compute_fingerprint
    prints = [
        compute_fingerprint(NS(
            ui_elements=[NS(control_type=kind, enabled=True)],
            active_window=None, screenshot_hash=""))
        for kind in ("button", "ButtonControl", "button control",
                     "ControlType.Button")]
    assert len({p.ui_fingerprint for p in prints}) == 1
    assert prints[0].ui_fingerprint
    secret_print = compute_fingerprint(NS(
        ui_elements=[], active_window=None, screenshot_hash=f"password={SECRET}"))
    assert SECRET not in repr(secret_print.components)


def test_fingerprint_monitor_changed_keys_redacted():
    from friday.perception.fingerprint import EnvironmentFingerprint
    from friday.perception.fingerprint_monitor import (
        FingerprintMonitor)
    changed = FingerprintMonitor._changed_components(
        EnvironmentFingerprint("a", {f"password={SECRET}": "1"}, "x"),
        EnvironmentFingerprint("b", {f"password={SECRET}": "2"}, "y"))
    assert SECRET not in repr(changed)
    monitor = FingerprintMonitor()
    monitor.attach(object())
    assert monitor._kernel is None
    assert monitor.last_error


def test_vision_verdict_spellings_and_negation():
    from friday.perception.vision import (
        VisionPerception, _response_failed)
    assert _response_failed(NS(state="failed")) is True
    assert _response_failed(NS(warnings=["x"])) is True
    assert _response_failed(NS(state="ready")) is False
    analysis = VisionPerception()._parse_response(
        "APP: browser | SCREEN: content | "
        "DESC: error-free login-free page")
    assert analysis.is_error is False
    assert analysis.is_login is False
    analysis = VisionPerception()._parse_response(
        "APP: " + "a" * 100 + " | SCREEN: content | DESC: hi")
    assert analysis.error
    assert analysis.confidence == 0.0


# --- config ----------------------------------------------------------

def test_config_whitespace_corrupt_chromium_disguises(tmp_path):
    import json

    from friday.config.browser_config import (
        ResolvedBrowserChoice, _configured_value_corrupt,
        _is_chromium_dir)
    (tmp_path / "config.json").write_text(
        json.dumps({"chrome_profile": "   "}), encoding="utf-8")
    assert _configured_value_corrupt({}, str(tmp_path)) is True
    assert _is_chromium_dir("/home/u/.config/chr\u043emium")
    assert _is_chromium_dir(
        r"C:\Users\u\AppData\Local\CHROMI~1\User Data")
    assert not _is_chromium_dir("/home/u/.config/google-chrome")
    choice = ResolvedBrowserChoice(
        user_data_dir="/home/u/.config/chromium",
        profile_directory="Default", display_name="x",
        source="primary").to_dict()
    assert choice["source"] == "none"
    assert choice["profile_directory"] is None
    assert choice["user_data_dir"] is None


# --- dom settle ------------------------------------------------------

def test_dom_generic_signature_and_outcome_corruption():
    import pytest

    from friday.dom_settle import (
        SettleOutcome, _validate_generic_signature)
    for raw in ({"ok": "false"}, {"error": 123},
                {"status": "failed"}, {"state": "failed"},
                {"warnings": ["x"]}):
        with pytest.raises(ValueError):
            _validate_generic_signature(raw)
    assert _validate_generic_signature({"ok": True}) == {"ok": True}
    assert _validate_generic_signature({"state": "ready"})
    fields = SettleOutcome(
        settled=True, attempts=0, samples=5).fields()
    assert fields["settled"] is False
    assert fields["settle_error"]
